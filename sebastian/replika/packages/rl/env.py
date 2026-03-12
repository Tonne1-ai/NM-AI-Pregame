"""
Gymnasium-kompatibelt miljø for Replika – PPO/A2C/DQN.
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

# Replika root
_REPLIKA = Path(__file__).resolve().parent.parent.parent
if str(_REPLIKA) not in sys.path:
    sys.path.insert(0, str(_REPLIKA))

from replika.packages.engine.simulator import GroceryEngine
from replika.packages.shared.types import GameState

try:
    import gymnasium as gym
    from gymnasium import spaces
except ImportError:
    gym = None
    spaces = None


def encode_state(state: GameState, grid_channels: int = 16) -> dict[str, np.ndarray]:
    """
    Encode state til tensor-lignende arrays.
    grid: (C, H, W) med kanaler for wall, bot, item-type, drop, order-need, etc.
    global: vektor med round, score, inventory-flatten.
    """
    w, h = state.grid.width, state.grid.height
    grid = np.zeros((grid_channels, h, w), dtype=np.float32)
    # 0: wall
    for (x, y) in state.grid.walls:
        if 0 <= x < w and 0 <= y < h:
            grid[0, y, x] = 1.0
    # 1: bot occupancy
    for b in state.bots:
        x, y = b.position[0], b.position[1]
        if 0 <= x < w and 0 <= y < h:
            grid[1, y, x] = 1.0
    # 2: drop zones
    for (x, y) in state.drop_off_zones:
        if 0 <= x < w and 0 <= y < h:
            grid[2, y, x] = 1.0
    # 3–: item presence (en kanal per type eller gruppert)
    type_to_ch = {}
    ch = 3
    for i in state.items:
        if i.type not in type_to_ch:
            type_to_ch[i.type] = min(ch, grid_channels - 1)
            ch += 1
        x, y = i.position[0], i.position[1]
        if 0 <= x < w and 0 <= y < h:
            grid[type_to_ch[i.type], y, x] = 1.0
    # remaining: active order need (simplified: one channel)
    active = next((o for o in state.orders if o.status == "active"), None)
    if active:
        from collections import Counter
        need = Counter(active.items_required) - Counter(active.items_delivered)
        for i in state.items:
            if need.get(i.type, 0) > 0:
                x, y = i.position[0], i.position[1]
                if 0 <= x < w and 0 <= y < h:
                    grid[min(4, grid_channels - 1), y, x] = 1.0
                    break

    global_vec = np.zeros(64, dtype=np.float32)
    global_vec[0] = state.round / max(1, state.max_rounds)
    global_vec[1] = state.score / 100.0
    global_vec[2] = len(state.bots) / 20.0
    for i, b in enumerate(state.bots):
        if i < 10:
            global_vec[10 + i] = len(b.inventory) / 3.0
    # Koordinater for varer som trengs (active order) – så boten «ser» hvor den skal hente
    active = next((o for o in state.orders if o.status == "active"), None)
    if active and w > 0 and h > 0:
        from collections import Counter
        need = Counter(active.items_required) - Counter(active.items_delivered)
        idx = 0
        for item in state.items:
            if need.get(item.type, 0) <= 0:
                continue
            if idx >= 3:
                break
            x, y = item.position[0], item.position[1]
            global_vec[20 + idx * 2] = x / w
            global_vec[20 + idx * 2 + 1] = y / h
            need[item.type] -= 1
            idx += 1
    return {"grid": grid, "global": global_vec}


def _pad_grid(grid: np.ndarray, target_shape: tuple[int, ...]) -> np.ndarray:
    if grid.shape == target_shape:
        return grid
    pad = np.zeros(target_shape, dtype=np.float32)
    c, h, w = min(grid.shape[0], target_shape[0]), min(grid.shape[1], target_shape[1]), min(grid.shape[2], target_shape[2])
    pad[:c, :h, :w] = grid[:c, :h, :w]
    return pad


def decode_actions(raw_action: np.ndarray, n_bots: int) -> list[dict]:
    """MultiDiscrete [7]*n_bots -> list of {bot, action}."""
    actions = []
    ACTIONS = ["move_up", "move_down", "move_left", "move_right", "pick_up", "drop_off", "wait"]
    for i in range(n_bots):
        idx = int(raw_action[i]) if i < len(raw_action) else 6
        idx = max(0, min(6, idx))
        actions.append({"bot": i, "action": ACTIONS[idx]})
    return actions


def _adjacent_item_for_bot(state: GameState, bot_id: int) -> str | None:
    """Returner item_id for en vare som er nær (avstand 1) boten, helst en som trengs i active order."""
    from collections import Counter
    bot = next((b for b in state.bots if b.id == bot_id), None)
    if not bot:
        return None
    x, y = bot.position[0], bot.position[1]
    adjacent = {(x + dx, y + dy) for dx, dy in [(0, -1), (0, 1), (-1, 0), (1, 0)]}
    needed = set()
    active = next((o for o in state.orders if o.status == "active"), None)
    if active:
        req = Counter(active.items_required) - Counter(active.items_delivered)
        needed = set(req.elements())
    # Først: nødvendig for active order
    for i in state.items:
        if (i.position[0], i.position[1]) in adjacent and i.type in needed:
            return i.id
    # Ellers: hvilken som helst nær vare
    for i in state.items:
        if (i.position[0], i.position[1]) in adjacent:
            return i.id
    return None


def inject_pickup_item_ids(state: GameState, actions: list[dict]) -> None:
    """Fyll inn item_id for pick_up-actions slik at engine godtar dem (muterer actions)."""
    for a in actions:
        if a.get("action") != "pick_up":
            continue
        bot_id = a.get("bot", 0)
        item_id = _adjacent_item_for_bot(state, bot_id)
        if item_id:
            a["item_id"] = item_id


if gym is not None and spaces is not None:

    class GroceryBotEnv(gym.Env):
        metadata = {"render_modes": ["human", "rgb_array"]}

        def __init__(
            self,
            difficulty: str = "easy",
            seed: int = 0,
            complete_both_orders: bool = True,
            step_penalty: float = 0.0,
            observation_steps: int = 5,
            randomize_seed_on_reset: bool = False,
        ):
            super().__init__()
            self.engine = GroceryEngine(difficulty=difficulty, seed=seed)
            self._state = self.engine.reset()
            self.n_bots = len(self._state.bots)
            self.action_space = spaces.MultiDiscrete([7] * self.n_bots)
            self._grid_shape = (16, 18, 30)
            self.observation_space = spaces.Dict({
                "grid": spaces.Box(0, 1, shape=self._grid_shape, dtype=np.float32),
                "global": spaces.Box(-1e6, 1e6, shape=(64,), dtype=np.float32),
            })
            self._prev_score = 0
            self._orders_completed_this_episode = 0
            self._complete_both_orders = complete_both_orders
            self._step_penalty = step_penalty
            self._max_score_this_episode = 0
            self._steps_this_episode = 0
            self._observation_steps = observation_steps
            self._randomize_seed_on_reset = randomize_seed_on_reset
            self._rng = np.random.default_rng(seed)

        def reset(self, *, seed=None, options=None):
            if seed is not None:
                self.engine.seed = seed
            elif self._randomize_seed_on_reset:
                self.engine.seed = int(self._rng.integers(0, 1_000_000_000))
            self._state = self.engine.reset()
            self._prev_score = self._state.score
            self._orders_completed_this_episode = 0
            self._steps_this_episode = 0
            # Maks score: +1 per levert vare, +5 per fullført bestilling (2 ordre = 10)
            n_items = sum(len(o.items_required) for o in self._state.orders)
            n_orders = len(self._state.orders)
            self._max_score_this_episode = n_items + 5 * n_orders
            obs = encode_state(self._state)
            obs["grid"] = _pad_grid(obs["grid"], self._grid_shape)
            return obs, {}

        def step(self, action):
            self._steps_this_episode += 1
            actions = decode_actions(action, self.n_bots)
            inject_pickup_item_ids(self._state, actions)
            next_state, info, done = self.engine.step(actions)
            self._state = next_state
            obs = encode_state(next_state)
            obs["grid"] = _pad_grid(obs["grid"], self._grid_shape)
            reward = float(info.get("deliveries", 0)) * 1.0 + (5.0 if info.get("order_completed") else 0.0)
            reward += 0.15 * info.get("pickups", 0) - 0.05 * info.get("invalid", 0)
            reward += 0.8 * info.get("needed_pickup", 0)
            reward -= self._step_penalty if self._step_penalty > 0 else 0.01
            # Observasjonsfase: første N steg gir 0 reward så boten kan «se kartet» uten press
            if self._steps_this_episode <= self._observation_steps:
                reward = 0.0
            if info.get("order_completed"):
                self._orders_completed_this_episode += 1
            terminated = False
            truncated = done
            if self._complete_both_orders and self._orders_completed_this_episode >= 2:
                terminated = True
                reward += 20.0
            if terminated or truncated:
                info["score"] = self._state.score
                info["max_score"] = self._max_score_this_episode
                info["episode_steps"] = self._steps_this_episode
            return obs, reward, terminated, truncated, info
else:
    GroceryBotEnv = None  # type: ignore
