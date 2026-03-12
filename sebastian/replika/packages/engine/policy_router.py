"""
Viser til beste bot per difficulty: baseline eller RL-modell fra store.
Brukes av API og lokaltrening – én kilde for «beste» på tvers av alle maps.
"""
from __future__ import annotations

from typing import Any

from replika.packages.shared.store import get_best_policy_kind
from replika.packages.engine.baseline_bot import choose_baseline_actions
from replika.packages.shared.types import GameState

# Cache for RL-modell per difficulty (lazy load)
_rl_models: dict[str, Any] = {}


def _get_rl_model(difficulty: str):
    from replika.packages.shared.store import BEST_BOTS_DIR
    path = BEST_BOTS_DIR / difficulty / "model.zip"
    if not path.exists():
        return None
    if difficulty in _rl_models:
        return _rl_models[difficulty]
    try:
        from stable_baselines3 import PPO
        model = PPO.load(str(path))
        _rl_models[difficulty] = model
        return model
    except Exception:
        return None


def get_actions(state: GameState, difficulty: str, reservations: dict[str, int]) -> list[dict[str, Any]]:
    """
    Returner actions fra beste bot for denne difficulty (baseline eller RL).
    Gjelder alle maps – samme beste policy overalt.
    """
    policy = get_best_policy_kind(difficulty)
    if policy == "rl":
        model = _get_rl_model(difficulty)
        if model is not None:
            try:
                from replika.packages.rl.env import encode_state, decode_actions, _pad_grid, inject_pickup_item_ids
                obs = encode_state(state)
                obs["grid"] = _pad_grid(obs["grid"], (16, 18, 30))
                action, _ = model.predict(obs, deterministic=True)
                actions = decode_actions(action, len(state.bots))
                inject_pickup_item_ids(state, actions)
                return actions
            except Exception:
                pass
    return choose_baseline_actions(state, reservations)
