"""
Reward shaping for RL – brukes i env.step().
"""
from __future__ import annotations

from typing import Any


def compute_reward(
    info: dict[str, Any],
    prev_score: int,
    new_score: int,
    *,
    delivered_bonus: float = 1.0,
    order_bonus: float = 5.0,
    picked_relevant: float = 0.15,
    invalid_penalty: float = -0.05,
    idle_penalty: float = -0.03,
) -> float:
    reward = 0.0
    reward += delivered_bonus * info.get("deliveries", 0)
    if info.get("order_completed"):
        reward += order_bonus
    reward += picked_relevant * info.get("pickups", 0)
    reward += invalid_penalty * info.get("invalid", 0)
    # Idle: alle venter (kan utvides med antall wait-actions)
    return reward
