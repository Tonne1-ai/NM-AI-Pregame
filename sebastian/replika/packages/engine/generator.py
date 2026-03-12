"""
Generering av spill: last fra nivå-JSON (easy/medium/…) eller bruk egne koordinater/bestillingsrekkefølge.
Støtter injeksjon fra ekte API: item_positions, order_sequence.
"""
from __future__ import annotations

import json
import random
from pathlib import Path
from typing import Any

from replika.packages.shared.constants import DIFFICULTIES, ITEM_POOL
from replika.packages.shared.types import Bot, GameState, Grid, Item, Order
from replika.packages.engine.state import dict_to_game_state


def _border_walls(width: int, height: int) -> set[tuple[int, int]]:
    w = set()
    for x in range(width):
        w.add((x, 0))
        w.add((x, height - 1))
    for y in range(1, height - 1):
        w.add((0, y))
        w.add((width - 1, y))
    return w


def load_scenario_json(path: str | Path) -> dict[str, Any]:
    """Last scenario fra fil (samme format som seb/data/cache/scenarios/*.json)."""
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def build_state_from_scenario(
    scenario: dict[str, Any],
    seed: int = 0,
) -> GameState:
    """
    Bygg GameState fra et scenario-dict (fra nivå-fil eller API).
    Støtter:
    - grid: width, height, walls
    - items: [{ id, type, position }]  (koordinater for varer – kan komme fra ekte API)
    - drop_off, drop_off_zones
    - initial_orders / order_stream (bestillings rekkefølge – kan komme fra ekte API)
    """
    width = int(scenario.get("width", 16))
    height = int(scenario.get("height", 12))
    walls = scenario.get("walls", [])
    wall_set = {(int(p[0]), int(p[1])) for p in walls}
    if not wall_set:
        wall_set = _border_walls(width, height)

    drop_off_zones = scenario.get("drop_off_zones", [])
    if not drop_off_zones and "drop_off" in scenario:
        drop_off_zones = [scenario["drop_off"]]
    if not drop_off_zones:
        drop_off_zones = [[1, height - 2]]
    drop_off_zones = [(int(z[0]), int(z[1])) for z in drop_off_zones]

    items_raw = scenario.get("items", [])
    items = [
        Item(
            id=str(it["id"]),
            type=str(it["type"]),
            position=(int(it["position"][0]), int(it["position"][1])),
        )
        for it in items_raw
    ]

    difficulty = scenario.get("difficulty", "medium")
    spec = DIFFICULTIES.get(difficulty, DIFFICULTIES["medium"])
    n_bots = int(scenario.get("bots", spec["bots"]))
    max_rounds = int(scenario.get("max_rounds", spec["max_rounds"]))

    drop0 = drop_off_zones[0]
    bots = [Bot(id=i, position=(drop0[0], drop0[1]), inventory=[]) for i in range(n_bots)]

    order_stream = list(scenario.get("order_stream", []))
    initial_orders = list(scenario.get("initial_orders", []))
    rng = random.Random(seed)

    def next_order_items() -> list[str]:
        if order_stream:
            return [str(x) for x in order_stream.pop(0)]
        if initial_orders:
            return [str(x) for x in initial_orders.pop(0)]
        lo, hi = spec["order_size"]
        n = rng.randint(lo, hi)
        pool = ITEM_POOL[: spec["item_types"]]
        return [rng.choice(pool) for _ in range(n)]

    orders: list[Order] = []
    for i in range(2):
        req = next_order_items()
        orders.append(
            Order(
                id=f"order_{i}",
                items_required=req,
                items_delivered=[],
                complete=False,
                status="active" if i == 0 else "preview",
            )
        )

    return GameState(
        round=0,
        max_rounds=max_rounds,
        grid=Grid(width=width, height=height, walls=wall_set),
        bots=bots,
        items=items,
        orders=orders,
        drop_off_zones=drop_off_zones,
        score=0,
    )


def build_state_from_difficulty(
    difficulty: str,
    seed: int,
    item_positions: list[tuple[tuple[int, int], str]] | None = None,
    order_sequence: list[list[str]] | None = None,
) -> GameState:
    """
    Bygg state fra difficulty-preset. Kan overstyre:
    - item_positions: [( (x,y), item_type ), ...] for koordinater for varer (fra ekte API)
    - order_sequence: [ ["milk","bread"], ["eggs"], ... ] for bestillings rekkefølge (fra ekte API)
    """
    spec = DIFFICULTIES.get(difficulty, DIFFICULTIES["medium"])
    width, height = spec["grid"]
    scenario: dict[str, Any] = {
        "width": width,
        "height": height,
        "walls": [[x, y] for x, y in _border_walls(width, height)],
        "difficulty": difficulty,
        "bots": spec["bots"],
        "max_rounds": spec["max_rounds"],
        "drop_off": [1, height - 2],
        "drop_off_zones": [[1, height - 2]],
        "items": [],
        "order_stream": order_sequence or [],
        "initial_orders": [],
    }
    rng = random.Random(seed)
    if item_positions:
        scenario["items"] = [
            {"id": f"item_{i}", "type": t, "position": [p[0], p[1]]}
            for i, (p, t) in enumerate(item_positions)
        ]
    else:
        # Generer hyller og plasser varer
        aisles = spec["aisles"]
        shelf_cols = aisles * 2
        x_start, x_end = 3, width - 3
        xs = [x_start + (x_end - x_start) * i // max(1, shelf_cols - 1) for i in range(shelf_cols)]
        center_y = height // 2
        positions: list[tuple[int, int]] = []
        for x in xs:
            for y in range(2, center_y - 1):
                positions.append((x, y))
            for y in range(center_y + 1, height - 2):
                positions.append((x, y))
        pool = ITEM_POOL[: spec["item_types"]]
        scenario["items"] = [
            {"id": f"item_{i}", "type": rng.choice(pool), "position": [x, y]}
            for i, (x, y) in enumerate(positions[: 4 * spec["item_types"]])
        ]
    return build_state_from_scenario(scenario, seed=seed)


def list_level_paths(data_dir: str | Path) -> list[Path]:
    """Finn alle scenario-json i data/maps eller seb/data/cache/scenarios."""
    data_dir = Path(data_dir)
    if not data_dir.exists():
        return []
    return list(data_dir.glob("**/*.json"))
