#!/usr/bin/env python3
"""
PettingZoo ParallelEnv wrapper for Grocery Bot simulator.
Used for MAPPO training.
"""

import numpy as np
from gymnasium import spaces
from pettingzoo import ParallelEnv

from simulator import GrocerySimulator, WAIT, PICK_UP, DROP_OFF
from strategy import calculate_needed_items


class GroceryEnv(ParallelEnv):
    """
    Multi-agent Grocery Bot environment.
    Agents: bot_0, bot_1, ..., bot_19 (Nightmare)
    """

    metadata = {"name": "grocery_bot_v0", "render_mode": []}

    def __init__(
        self,
        map_path: str = "map_snapshot.json",
        max_rounds: int = 500,
        item_respawn_rounds: int = 2,
        obs_dim: int = 64,
        seed: int | None = None,
    ):
        super().__init__()
        self.map_path = map_path
        self.max_rounds = max_rounds
        self.obs_dim = obs_dim
        self.sim = GrocerySimulator(
            map_path=map_path,
            max_rounds=max_rounds,
            item_respawn_rounds=item_respawn_rounds,
            seed=seed,
        )

        state = self.sim.get_state()
        self.num_bots = len(state["bots"])
        self.possible_agents = [f"bot_{i}" for i in range(self.num_bots)]

        # Build item type index mapping
        self._item_types = sorted(
            set(item["type"] for item in state["items"])
        )
        self._n_types = len(self._item_types)
        self._type_to_idx = {t: i for i, t in enumerate(self._item_types)}

        # Action space: 0=move_up, 1=move_down, 2=move_left, 3=move_right, 4=wait, 5=pick_up, 6=drop_off
        self._action_space = spaces.Discrete(7)
        self._observation_space = spaces.Box(
            low=-1.0,
            high=1.0,
            shape=(obs_dim,),
            dtype=np.float32,
        )

        self.observation_spaces = {a: self._observation_space for a in self.possible_agents}
        self.action_spaces = {a: self._action_space for a in self.possible_agents}

    def observation_space(self, agent):
        return self._observation_space

    def action_space(self, agent):
        return self._action_space

    def _get_obs(self, agent_id: int, state: dict) -> np.ndarray:
        """Build observation vector for one bot."""
        bots = state["bots"]
        items = state["items"]
        orders = state["orders"]
        drop_off_zones = [tuple(z) for z in state["drop_off_zones"]]
        width = state["grid"]["width"]
        height = state["grid"]["height"]

        bot = next(b for b in bots if b["id"] == agent_id)
        bx, by = tuple(bot["position"])
        inv = bot["inventory"]

        active_order = next((o for o in orders if o.get("status") == "active"), None)
        needed = calculate_needed_items(active_order) if active_order else {}
        needed_types = set(needed.keys())

        obs = np.zeros(self.obs_dim, dtype=np.float32)

        idx = 0

        # pos normalized (2)
        obs[idx] = bx / max(1, width - 1)
        obs[idx + 1] = by / max(1, height - 1)
        idx += 2

        # inv: count (1), useful count (1)
        obs[idx] = len(inv) / 3.0
        useful = sum(1 for t in inv if t in needed_types)
        obs[idx + 1] = useful / 3.0
        idx += 2

        # inv slots: type indices normalized (3)
        for i in range(3):
            if i < len(inv):
                t = inv[i]
                obs[idx] = self._type_to_idx.get(t, 0) / max(1, self._n_types - 1)
            else:
                obs[idx] = 0.0
            idx += 1

        # needed vector (n_types, capped at 21)
        n_needed = min(self._n_types, 21)
        for i in range(n_needed):
            t = self._item_types[i] if i < self._n_types else ""
            obs[idx] = 1.0 if t in needed_types else 0.0
            idx += 1

        # nearest 5 items: rel_x, rel_y, type (5*3)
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

        # pad to obs_dim
        while idx < self.obs_dim:
            obs[idx] = 0.0
            idx += 1

        return obs[: self.obs_dim].astype(np.float32)

    def reset(self, seed=None, options=None):
        if seed is not None:
            np.random.seed(seed)
        state = self.sim.reset()
        self.agents = self.possible_agents.copy()
        observations = {
            f"bot_{b['id']}": self._get_obs(b["id"], state)
            for b in state["bots"]
        }
        infos = {a: {} for a in self.agents}
        return observations, infos

    def step(self, actions):
        # Convert agent names to bot ids and action indices
        action_dict = {}
        for agent, act in actions.items():
            if agent in self.agents:
                bid = int(agent.split("_")[1])
                action_dict[bid] = int(act) if isinstance(act, (int, np.integer)) else int(act.item())

        # Fill missing with WAIT
        for b in self.sim._state["bots"]:
            if b["id"] not in action_dict:
                action_dict[b["id"]] = WAIT

        state, reward, terminated, truncated, info = self.sim.step(action_dict)

        # Shared reward for all agents
        rewards = {a: reward for a in self.agents}
        terminations = {a: terminated for a in self.agents}
        truncations = {a: truncated for a in self.agents}
        infos = {a: info for a in self.agents}

        if terminated or truncated:
            self.agents = []

        observations = {
            f"bot_{b['id']}": self._get_obs(b["id"], state)
            for b in state["bots"]
        }

        return observations, rewards, terminations, truncations, infos

    def close(self):
        pass


def test_env():
    """Test env with random policy."""
    import os
    map_path = os.path.join(os.path.dirname(__file__), "map_snapshot.json")
    env = GroceryEnv(map_path=map_path, max_rounds=50, obs_dim=64)
    obs, infos = env.reset(seed=42)
    print(f"Agents: {len(env.agents)}, obs shape: {list(obs.values())[0].shape}")

    total_reward = 0
    for _ in range(30):
        actions = {a: env.action_space(a).sample() for a in env.agents}
        obs, rewards, terms, truncs, infos = env.step(actions)
        r = list(rewards.values())[0]
        total_reward += r
        if truncs[env.agents[0]] or terms[env.agents[0]]:
            break
    print(f"Total reward: {total_reward:.2f}")
    print("Env test OK")


if __name__ == "__main__":
    test_env()
