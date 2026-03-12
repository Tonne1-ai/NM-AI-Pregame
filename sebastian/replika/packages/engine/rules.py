"""
Spillregler: validering av actions, kollisjonsløsning, apply move/pick/drop.
"""
from __future__ import annotations

from collections import Counter
from typing import Any

from replika.packages.shared.constants import INVENTORY_CAP, MOVE_DELTAS
from replika.packages.shared.types import Bot, GameState, Item, Order


def is_free_cell(
    pos: tuple[int, int],
    grid: Any,
    items: list[Item],
    occupied_by_bots: set[tuple[int, int]],
) -> bool:
    x, y = pos
    if x < 0 or y < 0 or x >= grid.width or y >= grid.height:
        return False
    if pos in grid.walls:
        return False
    if pos in {(i.position[0], i.position[1]) for i in items}:
        return False
    return pos not in occupied_by_bots


def resolve_moves(
    state: GameState,
    actions: list[dict[str, Any]],
) -> dict[int, tuple[int, int]]:
    """
    Deterministic conflict resolution:
    - Invalid move -> stay.
    - Two bots same cell -> both stay.
    - Swap A<->B -> both stay.
    Returns bot_id -> (nx, ny) for each bot that moves.
    """
    action_by_bot: dict[int, dict] = {}
    for a in actions:
        bot_id = a.get("bot")
        if bot_id is not None:
            action_by_bot[int(bot_id)] = a

    occupied = {(b.position[0], b.position[1]) for b in state.bots}
    item_cells = {(i.position[0], i.position[1]) for i in state.items}

    # Først: beregn intent per bot
    intents: dict[int, tuple[int, int]] = {}
    for bot in state.bots:
        bid = bot.id
        x, y = bot.position[0], bot.position[1]
        act = (action_by_bot.get(bid) or {}).get("action", "wait")
        if act in MOVE_DELTAS:
            dx, dy = MOVE_DELTAS[act]
            intents[bid] = (x + dx, y + dy)
        else:
            intents[bid] = (x, y)

    # Sjekk kollisjoner: ingen flytter til celle som annen bot også går til, eller swap
    moves: dict[int, tuple[int, int]] = {}
    for bot in state.bots:
        bid = bot.id
        target = intents.get(bid, bot.position)
        if target == bot.position:
            moves[bid] = bot.position
            continue
        # Utenfor grid / vegg / item
        if target[0] < 0 or target[1] < 0 or target[0] >= state.grid.width or target[1] >= state.grid.height:
            moves[bid] = bot.position
            continue
        if target in state.grid.walls or target in item_cells:
            moves[bid] = bot.position
            continue
        # Annen bot står allerede på target
        other_occupied = occupied - {(bot.position[0], bot.position[1])}
        if target in other_occupied:
            moves[bid] = bot.position
            continue
        # Swap: noen andre flytter til vår nåværende celle
        swap = False
        for other_id, other_target in intents.items():
            if other_id == bid:
                continue
            if other_target == bot.position:
                swap = True
                break
        if swap:
            moves[bid] = bot.position
            continue
        # To bots til samme tomme celle: prioritet lav bot_id først (deterministic)
        conflict = False
        for other_id, other_target in intents.items():
            if other_id == bid:
                continue
            if other_target == target and other_id < bid:
                conflict = True
                break
        if conflict:
            moves[bid] = bot.position
        else:
            moves[bid] = target

    return moves


def apply_step(
    state: GameState,
    actions: list[dict[str, Any]],
) -> tuple[GameState, dict[str, Any], bool]:
    """
    Apply actions; return (new_state, info, done).
    Arbeider på en kopi av state.
    """
    from replika.packages.engine.state import copy_state

    state = copy_state(state)
    action_by_bot = {int(a["bot"]): a for a in actions if "bot" in a}
    moves = resolve_moves(state, actions)

    # Apply movement
    for bot in state.bots:
        bot.position = moves.get(bot.id, bot.position)

    occupied = {(b.position[0], b.position[1]) for b in state.bots}
    info: dict[str, Any] = {"invalid": 0, "pickups": 0, "deliveries": 0, "order_completed": False, "needed_pickup": 0}

    # Varer som trengs (active + preview) – for belønning ved riktig plukk
    needed_types: set[str] = set()
    for o in state.orders:
        if o.status == "active":
            req = Counter(o.items_required) - Counter(o.items_delivered)
            needed_types.update(req.elements())
        elif o.status == "preview":
            needed_types.update(o.items_required)

    # Pick-up (only if adjacent and inventory not full)
    for bot in state.bots:
        act = (action_by_bot.get(bot.id) or {}).get("action", "wait")
        if act != "pick_up":
            continue
        if len(bot.inventory) >= INVENTORY_CAP:
            info["invalid"] += 1
            continue
        item_id = (action_by_bot.get(bot.id) or {}).get("item_id")
        if not item_id:
            info["invalid"] += 1
            continue
        item = next((i for i in state.items if i.id == item_id), None)
        if not item:
            info["invalid"] += 1
            continue
        dx = abs(bot.position[0] - item.position[0])
        dy = abs(bot.position[1] - item.position[1])
        if dx + dy != 1:
            info["invalid"] += 1
            continue
        bot.inventory.append(item.type)
        state.items.remove(item)
        info["pickups"] += 1
        if item.type in needed_types:
            info["needed_pickup"] = info.get("needed_pickup", 0) + 1

    # Drop-off (only on drop zone, only for active order)
    active_order: Order | None = next((o for o in state.orders if o.status == "active"), None)
    if active_order:
        req = Counter(active_order.items_required)
        delivered = Counter(active_order.items_delivered)
        for bot in state.bots:
            act = (action_by_bot.get(bot.id) or {}).get("action", "wait")
            if act != "drop_off":
                continue
            pos_t = (bot.position[0], bot.position[1])
            if pos_t not in state.drop_off_zones:
                continue
            new_inv: list[str] = []
            for item_type in bot.inventory:
                if delivered[item_type] < req[item_type]:
                    delivered[item_type] += 1
                    active_order.items_delivered.append(item_type)
                    state.score += 1
                    info["deliveries"] += 1
                else:
                    new_inv.append(item_type)
            bot.inventory = new_inv
        if Counter(active_order.items_delivered) >= Counter(active_order.items_required):
            active_order.complete = True
            state.score += 5
            info["order_completed"] = True
            state.orders.remove(active_order)
            if state.orders:
                state.orders[0].status = "active"
            # Ny preview order legges til i simulator.step()

    state.round += 1
    done = state.round >= state.max_rounds
    return state, info, done
