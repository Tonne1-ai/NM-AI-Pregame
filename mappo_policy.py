#!/usr/bin/env python3
"""
MAPPO policy for Grocery Bot - converts game state to actions for the server.
"""

import os
from typing import Dict, List, Optional

import numpy as np
import torch

from strategy import calculate_needed_items

# Import ActorCritic from train_mappo (avoid circular import by importing inside get_actions if needed)
IDX_TO_ACTION = {
    0: "move_up",
    1: "move_down",
    2: "move_left",
    3: "move_right",
    4: "wait",
    5: "pick_up",
    6: "drop_off",
}


class MAPPOPolicy:
    """
    MAPPO policy that converts game state to server action format.
    Use only for Nightmare (20 bots); falls back to None for other difficulties.
    """

    def __init__(self, model_path: str, obs_dim: int = 64, device: Optional[torch.device] = None):
        self.model_path = model_path
        self.obs_dim = obs_dim
        self.device = device or torch.device("cuda" if torch.cuda.is_available() else "cpu")

        from train_mappo import ActorCritic

        state_dict = torch.load(model_path, map_location=self.device, weights_only=False)
        self.model = ActorCritic(obs_dim=obs_dim, n_actions=7, n_agents=20, hidden=128).to(
            self.device
        )
        self.model.load_state_dict(state_dict["model"])
        self.model.eval()

        self._item_types: List[str] = []
        self._type_to_idx: Dict[str, int] = {}
        self._n_types = 0

    def _update_type_mapping(self, state: Dict) -> None:
        """Build item type mapping from current state (for server compatibility)."""
        types = sorted(set(item["type"] for item in state["items"]))
        if types != self._item_types:
            self._item_types = types
            self._n_types = len(types)
            self._type_to_idx = {t: i for i, t in enumerate(types)}

    def _get_obs(self, agent_id: int, state: dict) -> np.ndarray:
        """Build observation vector for one bot (matches env_grocery._get_obs)."""
        bots = state["bots"]
        items = state["items"]
        orders = state["orders"]
        width = state["grid"]["width"]
        height = state["grid"]["height"]

        bot = next(b for b in bots if b["id"] == agent_id)
        bx, by = tuple(bot["position"])
        inv = bot["inventory"]

        active_order = next((o for o in orders if o.get("status") == "active"), None)
        needed = calculate_needed_items(active_order) if active_order else {}
        needed_types = set(needed.keys())

        preview_order = next((o for o in orders if o.get("status") == "preview"), None)
        if preview_order:
            needed_types |= set(preview_order["items_required"])

        obs = np.zeros(self.obs_dim, dtype=np.float32)
        idx = 0

        obs[idx] = bx / max(1, width - 1)
        obs[idx + 1] = by / max(1, height - 1)
        idx += 2

        obs[idx] = len(inv) / 3.0
        useful = sum(1 for t in inv if t in needed_types)
        obs[idx + 1] = useful / 3.0
        idx += 2

        for i in range(3):
            if i < len(inv):
                t = inv[i]
                obs[idx] = self._type_to_idx.get(t, 0) / max(1, self._n_types - 1)
            else:
                obs[idx] = 0.0
            idx += 1

        n_needed = min(self._n_types, 21)
        for i in range(n_needed):
            t = self._item_types[i] if i < self._n_types else ""
            obs[idx] = 1.0 if t in needed_types else 0.0
            idx += 1

        sorted_items = sorted(
            items,
            key=lambda it: abs(bx - it["position"][0]) + abs(by - it["position"][1]),
        )[:5]
        for item in sorted_items:
            ix, iy = item["position"]
            obs[idx] = (ix - bx) / max(1, width)
            obs[idx + 1] = (iy - by) / max(1, height)
            obs[idx + 2] = self._type_to_idx.get(item["type"], 0) / max(1, self._n_types - 1)
            idx += 3

        while idx < self.obs_dim:
            obs[idx] = 0.0
            idx += 1

        return obs[: self.obs_dim].astype(np.float32)

    def _resolve_pick_up(self, bot_id: int, state: dict) -> Optional[str]:
        """Find item_id for pick_up when bot is adjacent to a matching item."""
        bots = state["bots"]
        items = state["items"]
        orders = state["orders"]

        bot = next(b for b in bots if b["id"] == bot_id)
        bx, by = tuple(bot["position"])
        if len(bot["inventory"]) >= 3:
            return None

        active_order = next((o for o in orders if o.get("status") == "active"), None)
        needed = calculate_needed_items(active_order) if active_order else {}
        needed_types = set(needed.keys())
        preview_order = next((o for o in orders if o.get("status") == "preview"), None)
        if preview_order:
            needed_types |= set(preview_order["items_required"])

        for item in items:
            ix, iy = item["position"]
            if abs(bx - ix) + abs(by - iy) == 1 and item["type"] in needed_types:
                return item["id"]
        return None

    def get_actions(self, state: Dict) -> List[Dict]:
        """
        Convert game state to server action format.
        Returns list of {"bot": id, "action": str, "item_id": str?}.
        Only used for Nightmare (20 bots); returns empty list if bot count != 20.
        """
        bots = state["bots"]
        if len(bots) != 20:
            return []

        self._update_type_mapping(state)

        agent_obs_list = [self._get_obs(b["id"], state) for b in bots]
        obs_batch = np.stack(agent_obs_list)
        global_obs = obs_batch.flatten()

        obs_t = torch.FloatTensor(obs_batch).to(self.device)
        global_t = torch.FloatTensor(global_obs).unsqueeze(0).expand(20, -1).to(self.device)

        with torch.no_grad():
            actions, _, _, _ = self.model.get_action(obs_t, global_t, deterministic=True)

        actions_np = actions.cpu().numpy()
        result = []

        for i, bot in enumerate(bots):
            bid = bot["id"]
            act_idx = int(actions_np[i])
            action_name = IDX_TO_ACTION[act_idx]

            if action_name == "pick_up":
                item_id = self._resolve_pick_up(bid, state)
                if item_id:
                    result.append({"bot": bid, "action": "pick_up", "item_id": item_id})
                else:
                    result.append({"bot": bid, "action": "wait"})
            else:
                result.append({"bot": bid, "action": action_name})

        return result
