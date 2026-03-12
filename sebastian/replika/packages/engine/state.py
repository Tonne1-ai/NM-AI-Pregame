"""
Game state – konvertering til/fra dict og oppdateringer.
"""
from __future__ import annotations

from typing import Any

from replika.packages.shared.types import Bot, GameState, Grid, Item, Order


def dict_to_grid(d: dict[str, Any]) -> Grid:
    walls = d.get("walls", [])
    return Grid(
        width=int(d["width"]),
        height=int(d["height"]),
        walls={tuple(int(x) for x in p) for p in walls},
    )


def dict_to_bot(d: dict[str, Any]) -> Bot:
    pos = d.get("position", [0, 0])
    return Bot(
        id=int(d["id"]),
        position=(int(pos[0]), int(pos[1])),
        inventory=list(d.get("inventory", [])),
    )


def dict_to_item(d: dict[str, Any]) -> Item:
    pos = d.get("position", [0, 0])
    return Item(
        id=str(d["id"]),
        type=str(d["type"]),
        position=(int(pos[0]), int(pos[1])),
        reserved_by=d.get("reserved_by"),
    )


def dict_to_order(d: dict[str, Any]) -> Order:
    return Order(
        id=str(d["id"]),
        items_required=[str(x) for x in d.get("items_required", [])],
        items_delivered=[str(x) for x in d.get("items_delivered", [])],
        complete=bool(d.get("complete", False)),
        status=str(d.get("status", "active")),
    )


def dict_to_game_state(d: dict[str, Any]) -> GameState:
    grid = dict_to_grid(d.get("grid", {"width": 16, "height": 12, "walls": []}))
    drop_zones = [(int(z[0]), int(z[1])) for z in d.get("drop_off_zones", [])]
    if not drop_zones and "drop_off" in d:
        drop_zones = [(int(d["drop_off"][0]), int(d["drop_off"][1]))]
    return GameState(
        round=int(d.get("round", 0)),
        max_rounds=int(d.get("max_rounds", 300)),
        grid=grid,
        bots=[dict_to_bot(b) for b in d.get("bots", [])],
        items=[dict_to_item(i) for i in d.get("items", [])],
        orders=[dict_to_order(o) for o in d.get("orders", [])],
        drop_off_zones=drop_zones,
        score=int(d.get("score", 0)),
    )


def copy_state(state: GameState) -> GameState:
    """Dyp kopi av state (for simulator step)."""
    return GameState(
        round=state.round,
        max_rounds=state.max_rounds,
        grid=Grid(state.grid.width, state.grid.height, set(state.grid.walls)),
        bots=[Bot(b.id, (b.position[0], b.position[1]), list(b.inventory)) for b in state.bots],
        items=[Item(i.id, i.type, (i.position[0], i.position[1]), i.reserved_by) for i in state.items],
        orders=[
            Order(o.id, list(o.items_required), list(o.items_delivered), o.complete, o.status)
            for o in state.orders
        ],
        drop_off_zones=list(state.drop_off_zones),
        score=state.score,
    )
