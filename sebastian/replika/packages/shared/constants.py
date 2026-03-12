"""
Felles konstanter for Replika – matcher gameplay fra hovedspillet.
"""
from typing import Literal

ActionType = Literal[
    "move_up",
    "move_down",
    "move_left",
    "move_right",
    "pick_up",
    "drop_off",
    "wait",
]

MOVE_ACTIONS: tuple[ActionType, ...] = ("move_up", "move_down", "move_left", "move_right")
MOVE_DELTAS: dict[str, tuple[int, int]] = {
    "move_up": (0, -1),
    "move_down": (0, 1),
    "move_left": (-1, 0),
    "move_right": (1, 0),
}

INVENTORY_CAP = 3

DIFFICULTIES = {
    "easy": {
        "grid": (12, 10),
        "bots": 1,
        "aisles": 2,
        "item_types": 4,
        "order_size": (3, 4),
        "drop_zones": 1,
        "max_rounds": 300,
    },
    "medium": {
        "grid": (16, 12),
        "bots": 3,
        "aisles": 3,
        "item_types": 8,
        "order_size": (3, 5),
        "drop_zones": 1,
        "max_rounds": 300,
    },
    "hard": {
        "grid": (22, 14),
        "bots": 5,
        "aisles": 4,
        "item_types": 12,
        "order_size": (3, 5),
        "drop_zones": 1,
        "max_rounds": 300,
    },
    "expert": {
        "grid": (28, 18),
        "bots": 10,
        "aisles": 5,
        "item_types": 16,
        "order_size": (4, 6),
        "drop_zones": 1,
        "max_rounds": 300,
    },
    "nightmare": {
        "grid": (30, 18),
        "bots": 20,
        "aisles": 6,
        "item_types": 21,
        "order_size": (4, 7),
        "drop_zones": 3,
        "max_rounds": 500,
    },
}

ITEM_POOL = (
    "milk", "bread", "eggs", "butter", "cheese", "yogurt", "apple", "banana", "orange", "tomato",
    "potato", "onion", "carrot", "chicken", "beef", "rice", "pasta", "beans", "cereal", "coffee", "tea",
)
