"""
Datastrukturer for Replika – 1:1 med gameplay-regler.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

ActionType = Literal["move_up", "move_down", "move_left", "move_right", "pick_up", "drop_off", "wait"]
OrderStatus = Literal["active", "preview"]


@dataclass
class Bot:
    id: int
    position: tuple[int, int]
    inventory: list[str] = field(default_factory=list)


@dataclass
class Item:
    id: str
    type: str
    position: tuple[int, int]
    reserved_by: int | None = None


@dataclass
class Order:
    id: str
    items_required: list[str]
    items_delivered: list[str]
    complete: bool
    status: OrderStatus


@dataclass
class Grid:
    width: int
    height: int
    walls: set[tuple[int, int]]


@dataclass
class GameState:
    round: int
    max_rounds: int
    grid: Grid
    bots: list[Bot]
    items: list[Item]
    orders: list[Order]
    drop_off_zones: list[tuple[int, int]]
    score: int
