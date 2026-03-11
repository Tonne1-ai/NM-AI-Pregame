#!/usr/bin/env python3
"""
Local Grocery Bot simulator - emulates the game server logic.
Used for offline RL training with MAPPO.
"""

import copy
import json
import random
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

from strategy import calculate_needed_items, get_useful_inventory_items

# Action indices (matches env_grocery.py)
MOVE_UP, MOVE_DOWN, MOVE_LEFT, MOVE_RIGHT = 0, 1, 2, 3
WAIT, PICK_UP, DROP_OFF = 4, 5, 6

ACTION_TO_DELTA = {
    MOVE_UP: (0, -1),
    MOVE_DOWN: (0, 1),
    MOVE_LEFT: (-1, 0),
    MOVE_RIGHT: (1, 0),
}


def load_map_from_json(path: str) -> Dict:
    """Load game state from captured map JSON."""
    with open(path) as f:
        data = json.load(f)
    # Ensure we have the right structure
    if "grid" not in data:
        raise ValueError("Invalid map: missing grid")
    if "bots" not in data:
        raise ValueError("Invalid map: missing bots")
    if "items" not in data:
        raise ValueError("Invalid map: missing items")
    if "orders" not in data:
        raise ValueError("Invalid map: missing orders")
    drop_off = data.get("drop_off")
    if not data.get("drop_off_zones") and not drop_off:
        raise ValueError("Invalid map: missing drop_off or drop_off_zones")
    if not data.get("drop_off_zones"):
        data["drop_off_zones"] = [drop_off]
    return data


class GrocerySimulator:
    """
    Local simulator for Grocery Bot game.
    Implements move, pick_up, drop_off logic with collision handling.
    """

    def __init__(
        self,
        map_path: Optional[str] = None,
        state: Optional[Dict] = None,
        max_rounds: int = 500,
        item_respawn_rounds: int = 2,
        seed: Optional[int] = None,
    ):
        """
        Args:
            map_path: Path to map JSON (e.g. map_snapshot.json)
            state: Alternatively, pass initial state dict directly
            max_rounds: Maximum rounds per episode
            item_respawn_rounds: Rounds until picked item respawns (0 = no respawn)
            seed: Random seed for order generation
        """
        if state is not None:
            self._state = copy.deepcopy(state)
        elif map_path:
            self._state = load_map_from_json(map_path)
        else:
            raise ValueError("Provide map_path or state")

        self.max_rounds = max_rounds
        self.item_respawn_rounds = item_respawn_rounds
        self._rng = random.Random(seed)

        # Build static map data
        grid = self._state["grid"]
        self.width = grid["width"]
        self.height = grid["height"]
        self.walls: Set[Tuple[int, int]] = set(tuple(p) for p in grid["walls"])
        self.drop_off_zones: List[Tuple[int, int]] = [
            tuple(z) for z in self._state["drop_off_zones"]
        ]
        self.drop_off_set = set(self.drop_off_zones)

        # Shelves = item positions (physical obstacles, persist even when item picked)
        self._shelf_positions: Set[Tuple[int, int]] = set()
        for item in self._state["items"]:
            self._shelf_positions.add(tuple(item["position"]))

        # Item types available on map (for order generation)
        self._item_types: List[str] = list(
            set(item["type"] for item in self._state["items"])
        )

        # Pending respawns: (round_to_respawn, item_dict)
        self._respawn_queue: List[Tuple[int, Dict]] = []

    def reset(self) -> Dict:
        """Reset to initial state. Returns current state."""
        if hasattr(self, "_initial_state"):
            self._state = copy.deepcopy(self._initial_state)
        else:
            self._initial_state = copy.deepcopy(self._state)
        self._state["round"] = 0
        self._state["score"] = 0
        self._respawn_queue = []
        # Ensure first order is active
        for o in self._state["orders"]:
            o["items_delivered"] = []
            o["complete"] = False
        if self._state["orders"]:
            self._state["orders"][0]["status"] = "active"
            for o in self._state["orders"][1:]:
                o["status"] = "preview"
        return self.get_state()

    def get_state(self) -> Dict:
        """Return copy of current game state."""
        return copy.deepcopy(self._state)

    def _get_shelves(self) -> Set[Tuple[int, int]]:
        """Shelves = walls + current item positions (shelves with items)."""
        shelves = set(self._shelf_positions)
        for item in self._state["items"]:
            shelves.add(tuple(item["position"]))
        return shelves

    def _get_occupied(self, exclude_bot_id: Optional[int] = None) -> Set[Tuple[int, int]]:
        """Positions occupied by bots."""
        occupied = set()
        spawn_pos = tuple(self._state["bots"][0]["position"]) if self._state["bots"] else None
        for bot in self._state["bots"]:
            if exclude_bot_id is not None and bot["id"] == exclude_bot_id:
                continue
            pos = tuple(bot["position"])
            # At spawn, multiple bots can stack (don't count as blocking)
            if spawn_pos and pos == spawn_pos and len(self._state["bots"]) > 1:
                # Only first bot at spawn "occupies" for move purposes - actually no
                # GAME_SPEC: "except spawn" - so at spawn we don't block. So we only
                # add to occupied if NOT spawn. Actually: when moving OUT of spawn,
                # we need to not block. When moving TO a cell, we block if someone
                # is there. So we add all bot positions to occupied, but when
                # checking "can I move here", we allow if we're at spawn and
                # someone else is at spawn - they're the same cell. So actually
                # we should add all positions. The "except spawn" means multiple
                # can START there. So at init, all at spawn. When bot 0 moves
                # to (28,15), that cell is now occupied. Bot 1 can't move there.
                # So we add all current positions.
                pass
            occupied.add(pos)
        return occupied

    def _generate_order(self) -> Dict:
        """Generate new order from available item types."""
        n_items = min(
            len(self._item_types),
            self._rng.randint(4, 6),
        )
        types = self._rng.sample(self._item_types, n_items)
        return {
            "id": f"order_{len(self._state['orders'])}",
            "items_required": types,
            "items_delivered": [],
            "complete": False,
            "status": "preview",
        }

    def _complete_order_and_advance(self) -> int:
        """When active order is complete, advance to next. Returns order bonus (+5)."""
        orders = self._state["orders"]
        active = next((o for o in orders if o.get("status") == "active"), None)
        if not active or not active.get("complete"):
            return 0

        # Mark complete, get bonus
        bonus = 5
        self._state["score"] += bonus

        # Promote preview to active
        preview = next((o for o in orders if o.get("status") == "preview"), None)
        if preview:
            preview["status"] = "active"
        else:
            # Generate new preview order
            new_order = self._generate_order()
            new_order["status"] = "preview"
            orders.append(new_order)

        # Remove completed order from active slot (we keep it for history, but
        # the next one is now active)
        active["status"] = "completed"
        return bonus

    def step(self, actions: Dict[int, int]) -> Tuple[Dict, float, bool, bool, Dict]:
        """
        Apply actions for all bots. Actions: bot_id -> action_idx (0-6).

        Returns:
            (state, reward, terminated, truncated, info)
        """
        state = self._state
        round_num = state["round"]
        if round_num >= self.max_rounds:
            return self.get_state(), 0.0, False, True, {"round": round_num}

        bots = state["bots"]
        items = state["items"]
        orders = state["orders"]
        active_order = next((o for o in orders if o.get("status") == "active"), None)
        needed = calculate_needed_items(active_order) if active_order else {}
        needed_types = set(needed.keys()) if needed else set()

        # Preview types for pre-picking
        preview_order = next((o for o in orders if o.get("status") == "preview"), None)
        preview_types = set(preview_order["items_required"]) if preview_order else set()
        allowed_pick_types = needed_types | preview_types

        # Process respawns
        while self._respawn_queue and self._respawn_queue[0][0] <= round_num:
            _, item = self._respawn_queue.pop(0)
            items.append(item)

        # Compute desired positions for moves (resolve collisions)
        # Process in bot order: dest blocked if occupied by committed bots or bots not yet processed
        desired_positions: Dict[int, Tuple[int, int]] = {}
        committed_cells: Set[Tuple[int, int]] = set()

        for i, bot in enumerate(bots):
            bid = bot["id"]
            action = actions.get(bid, WAIT)
            bx, by = tuple(bot["position"])

            if action in (MOVE_UP, MOVE_DOWN, MOVE_LEFT, MOVE_RIGHT):
                dx, dy = ACTION_TO_DELTA[action]
                nx, ny = bx + dx, by + dy
                dest = (nx, ny)

                # Bounds
                if nx < 0 or nx >= self.width or ny < 0 or ny >= self.height:
                    desired_positions[bid] = (bx, by)
                    committed_cells.add((bx, by))
                    continue

                # Obstacles
                shelves = self._get_shelves()
                if dest in self.walls or dest in shelves:
                    desired_positions[bid] = (bx, by)
                    committed_cells.add((bx, by))
                    continue

                # Collision: dest occupied by committed bots or by bots not yet processed
                occupied = committed_cells | {
                    tuple(bots[j]["position"]) for j in range(i + 1, len(bots))
                }
                if dest in occupied:
                    desired_positions[bid] = (bx, by)
                else:
                    desired_positions[bid] = dest
                committed_cells.add(desired_positions[bid])
            else:
                desired_positions[bid] = (bx, by)
                committed_cells.add((bx, by))

        # Apply moves
        for bot in bots:
            bid = bot["id"]
            bot["position"] = list(desired_positions[bid])

        # Process pick_up and drop_off (order matters for drop_off - process all)
        reward = 0.0
        items_to_remove: List[str] = []
        items_to_respawn: List[Dict] = []

        for bot in bots:
            bid = bot["id"]
            action = actions.get(bid, WAIT)
            bx, by = tuple(bot["position"])

            if action == PICK_UP:
                if len(bot["inventory"]) >= 3:
                    continue
                # Find adjacent item matching order or preview
                for item in items:
                    if item["id"] in items_to_remove:
                        continue
                    ix, iy = item["position"]
                    if abs(bx - ix) + abs(by - iy) == 1:
                        if item["type"] in allowed_pick_types:
                            bot["inventory"].append(item["type"])
                            items_to_remove.append(item["id"])
                            if self.item_respawn_rounds > 0:
                                respawn_round = round_num + self.item_respawn_rounds
                                self._respawn_queue.append((respawn_round, copy.deepcopy(item)))
                            break

            elif action == DROP_OFF:
                at_dropoff = (bx, by) in self.drop_off_set
                if not at_dropoff or not active_order:
                    continue
                useful = get_useful_inventory_items(bot["inventory"], needed)
                if not useful:
                    continue
                for item_type in useful:
                    if item_type in bot["inventory"]:
                        bot["inventory"].remove(item_type)
                        active_order["items_delivered"].append(item_type)
                        reward += 1.0
                        self._state["score"] += 1

        # Remove picked items
        self._state["items"] = [i for i in items if i["id"] not in items_to_remove]

        # Check order completion
        if active_order:
            needed_after = calculate_needed_items(active_order)
            if not needed_after:
                active_order["complete"] = True
                reward += self._complete_order_and_advance()

        # Small step penalty to encourage speed
        reward -= 0.01

        state["round"] += 1
        terminated = False
        truncated = state["round"] >= self.max_rounds

        info = {
            "round": state["round"],
            "score": state["score"],
            "items_delivered": sum(1 for b in bots for _ in b["inventory"]),
        }
        return self.get_state(), reward, terminated, truncated, info


def test_simulator():
    """Test simulator with hardcoded actions."""
    map_path = Path(__file__).parent / "map_snapshot.json"
    sim = GrocerySimulator(map_path=str(map_path), max_rounds=20, item_respawn_rounds=0)
    state = sim.reset()
    print(f"Initial: round={state['round']}, bots={len(state['bots'])}, items={len(state['items'])}")

    # Run a few rounds with random moves
    for _ in range(10):
        actions = {}
        for bot in state["bots"]:
            actions[bot["id"]] = random.randint(0, 6)
        state, reward, term, trunc, info = sim.step(actions)
        print(f"  Round {info['round']}: score={state['score']}, reward={reward:.2f}")
        if trunc:
            break

    print("Simulator test OK")


if __name__ == "__main__":
    test_simulator()
