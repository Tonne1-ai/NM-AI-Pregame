"""
Heuristisk baseline-bot: prioriter active order, reserver items, BFS mot nærmeste mål.
Kan brukes i WebSocket-klient eller som imitation-baseline for RL.
"""
from __future__ import annotations

from collections import Counter
from typing import Any

from replika.packages.shared.types import GameState
from replika.packages.engine.pathfinding import bfs_path, nearest_drop_zone, adjacent_pickup_cells


def active_needed_types(state: GameState) -> set[str]:
    active = next((o for o in state.orders if o.status == "active"), None)
    if not active:
        return set()
    req = Counter(active.items_required)
    delivered = Counter(active.items_delivered)
    return {t for t in req if req[t] > delivered[t]}


def preview_needed_types(state: GameState) -> set[str]:
    preview = next((o for o in state.orders if o.status == "preview"), None)
    if not preview:
        return set()
    return set(preview.items_required)


def score_target(
    bot_id: int,
    bot_pos: tuple[int, int],
    item: Any,
    state: GameState,
    reserved: dict[str, int],
    path_len: int,
) -> float:
    """Høyere = bedre mål. Prioritet active > preview, reservert av andre = dårlig."""
    pickup_cells = adjacent_pickup_cells(item.position, state.grid)
    if not pickup_cells:
        return -1e9
    blocked = {(b.position[0], b.position[1]) for b in state.bots}
    blocked |= {(i.position[0], i.position[1]) for i in state.items if i.id != item.id}
    best_d = 999
    for cell in pickup_cells:
        p = bfs_path(bot_pos, cell, blocked, state.grid)
        if p is not None and len(p) < best_d:
            best_d = len(p)
    if best_d == 999:
        return -1e9
    priority = 100.0 if item.type in active_needed_types(state) else 30.0
    if item.type in preview_needed_types(state):
        priority += 10.0
    if reserved.get(item.id) not in (None, bot_id):
        priority -= 1000.0
    return priority - 2.0 * best_d


def choose_baseline_actions(state: GameState, reservations: dict[str, int]) -> list[dict[str, Any]]:
    """
    Returner én action per bot. Reservation system: reservations[item_id] = bot_id.
    """
    actions = []
    active = next((o for o in state.orders if o.status == "active"), None)
    needed = Counter(active.items_required) - Counter(active.items_delivered) if active else Counter()
    drop_zones = state.drop_off_zones
    blocked = {(b.position[0], b.position[1]) for b in state.bots}
    item_cells = {(i.position[0], i.position[1]) for i in state.items}

    for bot in state.bots:
        bot_id = bot.id
        pos = (bot.position[0], bot.position[1])
        inv = list(bot.inventory)
        act: dict[str, Any] = {"bot": bot_id, "action": "wait"}

        # På drop zone med relevant last -> drop_off
        if pos in drop_zones and active:
            for t in inv:
                if needed.get(t, 0) > 0:
                    act["action"] = "drop_off"
                    break

        if act["action"] == "drop_off":
            actions.append(act)
            continue

        # Full inventory -> gå mot drop
        if len(inv) >= 3:
            dz = nearest_drop_zone(pos, drop_zones, blocked - {pos}, state.grid)
            if dz:
                path = bfs_path(pos, dz, blocked - {pos}, state.grid)
                if path and len(path) > 1:
                    nxt = path[1]
                    dx, dy = nxt[0] - pos[0], nxt[1] - pos[1]
                    for name, (dxd, dyd) in [("move_right", (1,0)), ("move_left", (-1,0)), ("move_down", (0,1)), ("move_up", (0,-1))]:
                        if (dxd, dyd) == (dx, dy):
                            act["action"] = name
                            break
            actions.append(act)
            continue

        # Finn beste item å gå mot
        best_score = -1e9
        best_item = None
        for item in state.items:
            s = score_target(bot_id, pos, item, state, reservations, 0)
            if s > best_score:
                best_score = s
                best_item = item

        if best_item is None:
            actions.append(act)
            continue

        pickup_cells = adjacent_pickup_cells(best_item.position, state.grid)
        target_cell = None
        best_d = 999
        for cell in pickup_cells:
            p = bfs_path(pos, cell, blocked - {pos}, state.grid)
            if p is not None and len(p) < best_d:
                best_d = len(p)
                target_cell = cell
        if target_cell is None:
            actions.append(act)
            continue

        # Adjacent til item -> pick_up
        if abs(pos[0] - best_item.position[0]) + abs(pos[1] - best_item.position[1]) == 1:
            act["action"] = "pick_up"
            act["item_id"] = best_item.id
            actions.append(act)
            continue

        path = bfs_path(pos, target_cell, blocked - {pos}, state.grid)
        if path and len(path) > 1:
            nxt = path[1]
            dx, dy = nxt[0] - pos[0], nxt[1] - pos[1]
            for name, (dxd, dyd) in [("move_right", (1,0)), ("move_left", (-1,0)), ("move_down", (0,1)), ("move_up", (0,-1))]:
                if (dxd, dyd) == (dx, dy):
                    act["action"] = name
                    break
        actions.append(act)
    return actions
