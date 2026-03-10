#!/usr/bin/env python3
"""
NM i AI 2026 - Grocery Bot Challenge
Main WebSocket client and game loop.
"""

import asyncio
import json
import ssl
import sys
import time
from collections import deque
from typing import Dict, List, Optional, Set, Tuple

import websockets

# #region agent log
def _dbg(loc: str, msg: str, data: dict, hid: str = ""):
    try:
        with open("/Users/tonne/NM-AI-Pregame/.cursor/debug-c8f63b.log", "a") as f:
            f.write(json.dumps({"id": f"log_{int(time.time()*1000)}", "timestamp": int(time.time()*1000), "location": loc, "message": msg, "data": data, "hypothesisId": hid}) + "\n")
    except Exception:
        pass
# #endregion

from pathfinding import get_move_towards_adjacent, get_next_move
from strategy import (
    BotCoordinator,
    ZoneManager,
    assign_bot_roles,
    assign_items_globally,
    calculate_needed_items,
    find_best_item_in_zone,
    find_best_multi_item_route,
    find_nearest_item,
    get_preview_items,
    get_useful_inventory_items,
    should_deliver,
    would_complete_order,
)


class GroceryBot:
    """Main bot controller for the Grocery Bot challenge."""
    
    def __init__(self, ws_url: str):
        self.ws_url = ws_url
        self.coordinator = BotCoordinator()
        self.zone_manager: Optional[ZoneManager] = None
        self.game_state: Optional[Dict] = None
        
        # Cached map data
        self.walls: Set[Tuple[int, int]] = set()
        self.shelves: Set[Tuple[int, int]] = set()
        self.width: int = 0
        self.height: int = 0
        # Multiple delivery bots - one per drop-off zone to avoid corridor deadlock
        self._delivery_bot_ids: Dict[int, Optional[int]] = {}  # zone_idx -> bot_id
        # Stuck detection: when move fails, treat target cell as blocked next round
        self._last_move: Dict[int, Tuple[Tuple[int, int], Tuple[int, int]]] = {}  # bot_id -> (from_pos, to_cell)
        self._prev_round_positions: Set[Tuple[int, int]] = set()
        self._bot_position_history: Dict[int, Tuple[int, int]] = {}
        self._bot_position_deque: Dict[int, deque] = {}  # ringbuffer of last 6 positions per bot (for oscillation detection)
        self._bot_stuck_rounds: Dict[int, int] = {}
        self._stuck_bot_ids: Set[int] = set()
        self._bot_routes: Dict[int, List[Dict]] = {}  # bot_id -> [item1, item2, ...] for multi-stop
        self._global_item_assignments: Dict[int, List[Dict]] = {}
        self._planned_bot_positions: Dict[int, Tuple[int, int]] = {}  # bot_id -> next pos (collision pred)
    
    def update_map_data(self, state: Dict):
        """Extract and cache map structure from game state."""
        if self.width == 0:  # First time setup
            grid = state["grid"]
            self.width = grid["width"]
            self.height = grid["height"]
            self.walls = set(tuple(pos) for pos in grid["walls"])
            
            # Initialize zone manager based on number of bots
            num_bots = len(state["bots"])
            self.zone_manager = ZoneManager(self.width, self.height, num_bots)
            print(f"Initialized {num_bots} bot(s) with {len(self.zone_manager.zones)} zone(s)")
            
            # Identify shelves (items are on shelves)
            # Shelves are item positions that aren't drop-off zones
            drop_off_zones = set(tuple(zone) for zone in state.get("drop_off_zones", [state["drop_off"]]))
            
            for item in state["items"]:
                pos = tuple(item["position"])
                if pos not in drop_off_zones:
                    self.shelves.add(pos)
            # #region agent log
            for cell in [(1,10), (2,10), (3,10)]:
                _dbg("bot.py:update_map_data", "Cell check", {"cell": cell, "in_walls": cell in self.walls, "in_shelves": cell in self.shelves, "drop_off_zones": list(drop_off_zones)}, "H1,H4")
            # #endregion
    
    def get_occupied_positions(self, exclude_bot_id: int) -> Set[Tuple[int, int]]:
        """Get positions occupied by other bots. Uses planned next positions for bots we've already decided."""
        if not self.game_state:
            return set()
        planned = getattr(self, "_planned_bot_positions", {})
        occupied = set()
        for bot in self.game_state["bots"]:
            if bot["id"] == exclude_bot_id:
                continue
            if bot["id"] in planned:
                occupied.add(planned[bot["id"]])
            else:
                occupied.add(tuple(bot["position"]))
        return occupied

    def get_occupied_and_blocked(self, exclude_bot_id: int) -> Set[Tuple[int, int]]:
        """Occupied positions + cells that failed to move into last round + predicted next positions."""
        occupied = self.get_occupied_positions(exclude_bot_id)
        blocked = getattr(self, "_blocked_this_round", set())
        return occupied | blocked
    
    def discover_hidden_obstacles(self, state: Dict):
        """When a bot tried to move to a cell and failed, it could be a hidden shelf
        OR a bot collision. We used to add to self.shelves permanently, but that
        caused too many false positives (bot-bot collisions misclassified as shelves),
        which blocked pathfinding and trapped delivery bots.
        
        DISABLED: Do not add to self.shelves. Rely on initial shelves from items,
        walls from grid, and _blocked_this_round for currently-occupied cells only.
        """
        pass  # No permanent obstacle discovery - too many false positives
    
    def get_blocked_cells_from_failed_moves(self, state: Dict) -> Set[Tuple[int, int]]:
        """Cells we tried to move to last round but failed - treat as blocked.
        Never block drop-off zones, or bots can never reach the only delivery point.
        Only block cells still occupied by another bot - avoids blocking cells that
        are now free (blocking bot moved away)."""
        drop_off_set = set(tuple(z) for z in state.get("drop_off_zones", [state["drop_off"]]))
        current_bot_positions = set(tuple(b["position"]) for b in state["bots"])
        blocked = set()
        for bot in state["bots"]:
            bid = bot["id"]
            if bid in self._last_move:
                from_pos, to_cell = self._last_move[bid]
                if tuple(bot["position"]) == from_pos and to_cell not in drop_off_set:
                    if to_cell in current_bot_positions:
                        blocked.add(to_cell)
        return blocked
    
    def record_move_attempt(self, bot_id: int, from_pos: Tuple[int, int], move: str):
        """Record that we're attempting this move for stuck detection."""
        move_to = {"move_down": (from_pos[0], from_pos[1]+1), "move_up": (from_pos[0], from_pos[1]-1),
                   "move_left": (from_pos[0]-1, from_pos[1]), "move_right": (from_pos[0]+1, from_pos[1])}
        to_cell = move_to.get(move)
        if to_cell:
            self._last_move[bot_id] = (from_pos, to_cell)
    
    def get_destination_cell(self, bot_pos: Tuple[int, int], action: str) -> Optional[Tuple[int, int]]:
        """Calculate destination cell from current position and move action."""
        move_deltas = {
            "move_down": (0, 1), "move_up": (0, -1),
            "move_left": (-1, 0), "move_right": (1, 0)
        }
        delta = move_deltas.get(action)
        if delta:
            return (bot_pos[0] + delta[0], bot_pos[1] + delta[1])
        return None
    
    def _is_adjacent_to_occupied_dropoff(
        self, bot_id: int, bot_pos: Tuple[int, int], drop_off_zones: List[List[int]]
    ) -> bool:
        """True if bot is adjacent (Manhattan 1) to a drop-off zone that is occupied by another bot."""
        occupied = self.get_occupied_positions(bot_id)
        bx, by = bot_pos
        for dz in drop_off_zones:
            zx, zy = dz[0], dz[1]
            if abs(bx - zx) + abs(by - zy) == 1 and (zx, zy) in occupied:
                return True
        return False
    
    def _navigate_to_dropoff(self, bot_id: int, bot_pos: Tuple[int, int],
                             drop_off_zones: List[List[int]]) -> Optional[str]:
        """Find path to any reachable drop-off zone. Use assigned drop-off first (spreads bots).
        When adjacent to an occupied zone, wait (return None) to avoid oscillating between zones."""
        if self._is_adjacent_to_occupied_dropoff(bot_id, bot_pos, drop_off_zones):
            return None
        occupied = self.get_occupied_and_blocked(bot_id)
        targets = [tuple(dz) for dz in drop_off_zones]

        # Prefer assigned drop-off first (balance distance + congestion), then by distance
        assigned = self.get_assigned_dropoff(bot_id, bot_pos, drop_off_zones)
        targets_sorted = [assigned] if assigned in targets else []
        targets_sorted += sorted(
            [t for t in targets if t != assigned],
            key=lambda z: abs(bot_pos[0] - z[0]) + abs(bot_pos[1] - z[1]),
        )

        for target in targets_sorted:
            move = get_next_move(bot_pos, target, self.walls, self.shelves, occupied,
                                self.width, self.height)
            if move:
                self.record_move_attempt(bot_id, bot_pos, move)
                return move

        for target in targets_sorted:
            move = get_next_move(bot_pos, target, self.walls, self.shelves, set(),
                                self.width, self.height)
            if move:
                self.record_move_attempt(bot_id, bot_pos, move)
                return move

        return None
    
    def _navigate_to_item(self, bot_id: int, bot_pos: Tuple[int, int],
                          item_pos: Tuple[int, int]) -> Optional[str]:
        """Navigate adjacent to an item, with retry through other bots."""
        occupied = self.get_occupied_and_blocked(bot_id)
        move = get_move_towards_adjacent(bot_pos, item_pos, self.walls, self.shelves,
                                         occupied, self.width, self.height)
        if not move:
            move = get_move_towards_adjacent(bot_pos, item_pos, self.walls, self.shelves,
                                             set(), self.width, self.height)
        if move:
            self.record_move_attempt(bot_id, bot_pos, move)
        return move
    
    def get_assigned_dropoff(self, bot_id: int, bot_pos: Tuple[int, int], 
                             drop_off_zones: List[List[int]]) -> Tuple[int, int]:
        """
        Get assigned drop-off zone for a bot.
        Assigns the nearest drop-off zone while avoiding congestion.
        
        Args:
            bot_id: Bot's ID
            bot_pos: Bot's current position
            drop_off_zones: List of available drop-off zones
        
        Returns:
            Assigned drop-off zone position (x, y)
        """
        if len(drop_off_zones) == 1:
            # Single zone: return it
            return tuple(drop_off_zones[0])
        
        # Count bots currently at or heading to each zone
        zone_congestion = [0] * len(drop_off_zones)
        
        if self.game_state:
            for bot in self.game_state["bots"]:
                # Count bots AT the zone
                for i, zone in enumerate(drop_off_zones):
                    if bot["position"] == zone:
                        zone_congestion[i] += 6  # Strong avoidance of full zones
                
                # Count bots NEAR the zone (within 3 cells)
                for i, zone in enumerate(drop_off_zones):
                    dist = abs(bot["position"][0] - zone[0]) + abs(bot["position"][1] - zone[1])
                    if 0 < dist <= 3:
                        zone_congestion[i] += 2
        
        # Find best zone: balance distance vs congestion
        best_score = float('inf')
        best_zone = drop_off_zones[0]
        
        for i, zone in enumerate(drop_off_zones):
            dist = abs(bot_pos[0] - zone[0]) + abs(bot_pos[1] - zone[1])
            congestion_penalty = zone_congestion[i] * 10
            congestion_cap = max(dist * 2, 15)  # So distance still wins when much closer
            score = dist + min(congestion_penalty, congestion_cap)
            
            if score < best_score:
                best_score = score
                best_zone = zone
        
        return tuple(best_zone)
    
    def check_zone_balance(self, state: Dict) -> bool:
        """
        Check if bots are balanced across zones in Nightmare mode.
        Returns True if rebalancing is needed.
        """
        if len(state.get("drop_off_zones", [])) < 3:
            return False  # Only for Nightmare
        
        if not self.zone_manager or len(self.zone_manager.zones) < 3:
            return False
        
        # Count bots per zone
        zone_counts = [0] * len(self.zone_manager.zones)
        for bot in state["bots"]:
            bot_zone_idx = bot["id"] % len(self.zone_manager.zones)
            zone_counts[bot_zone_idx] += 1
        
        # Check if imbalance > 6 bots
        return max(zone_counts) - min(zone_counts) > 6
    
    def decide_bot_action(self, bot: Dict, state: Dict) -> Dict:
        """
        Decide action for a single bot.
        
        Args:
            bot: Bot dict with id, position, inventory
            state: Full game state
        
        Returns:
            Action dict with bot id and action
        """
        bot_id = bot["id"]
        bx, by = bot["position"]
        inventory = bot["inventory"]
        
        items = state["items"]
        orders = state["orders"]
        drop_off_zones = state.get("drop_off_zones", [state["drop_off"]])
        
        # Get active order
        active_order = next((o for o in orders if o.get("status") == "active" and not o["complete"]), None)
        
        if not active_order:
            return {"bot": bot_id, "action": "wait"}
        
        # Calculate what's needed
        needed = calculate_needed_items(active_order)
        needed_types = set(needed.keys())
        useful_now = get_useful_inventory_items(inventory, needed)
        
        # #region agent log
        if state["round"] in (50, 100, 150) and len(inventory) > 0:
            _dbg("bot.py:should_deliver_check", "Order and inventory", {"round": state["round"], "bot_id": bot_id, "needed": needed, "inventory": inventory, "drop_off_zones": drop_off_zones}, "H5")
        # #endregion
        
        at_dropoff = any(bx == dz[0] and by == dz[1] for dz in drop_off_zones)
        
        # At drop-off with full useless inventory: spam drop_off (items may match when order changes)
        if at_dropoff and len(inventory) >= 3 and not useful_now:
            self._bot_routes.pop(bot_id, None)
            return {"bot": bot_id, "action": "drop_off"}
        
        # At drop-off with no useful items but room to collect: move away
        if at_dropoff and not useful_now and len(inventory) < 3:
            occupied = self.get_occupied_and_blocked(bot_id)
            # Try moving to any free adjacent cell to free the drop-off slot
            for dx, dy, move in [(0, -1, "move_up"), (0, 1, "move_down"), (-1, 0, "move_left"), (1, 0, "move_right")]:
                nx, ny = bx + dx, by + dy
                if 0 <= nx < self.width and 0 <= ny < self.height:
                    cell = (nx, ny)
                    if cell not in self.walls and cell not in self.shelves and cell not in occupied:
                        self.record_move_attempt(bot_id, (bx, by), move)
                        return {"bot": bot_id, "action": move}
        
        # On drop-off with useful items: always drop_off, never return a move.
        if at_dropoff and useful_now:
            self._bot_routes.pop(bot_id, None)
            return {"bot": bot_id, "action": "drop_off"}
        
        # Stuck escape: if we haven't moved in 5+ rounds and we're not on drop-off with useful items,
        # try moving to any free adjacent cell to break deadlocks.
        if bot_id in self._stuck_bot_ids and not (at_dropoff and useful_now):
            occupied = self.get_occupied_and_blocked(bot_id)
            dirs = [(0, -1, "move_up"), (-1, 0, "move_left"), (0, 1, "move_down"), (1, 0, "move_right")]
            start_idx = bot_id % 4
            dirs = dirs[start_idx:] + dirs[:start_idx]
            for dx, dy, mv in dirs:
                nx, ny = bx + dx, by + dy
                if 0 <= nx < self.width and 0 <= ny < self.height:
                    cell = (nx, ny)
                    if cell not in self.walls and cell not in self.shelves and cell not in occupied:
                        self.record_move_attempt(bot_id, (bx, by), mv)
                        return {"bot": bot_id, "action": mv}
        
        if should_deliver(bot, active_order, drop_off_zones):
            if at_dropoff:
                self._bot_routes.pop(bot_id, None)
                return {"bot": bot_id, "action": "drop_off"}
            move = self._navigate_to_dropoff(bot_id, (bx, by), drop_off_zones)
            if move:
                return {"bot": bot_id, "action": move}
            if self._is_adjacent_to_occupied_dropoff(bot_id, (bx, by), drop_off_zones):
                return {"bot": bot_id, "action": "wait"}
        
        useful = get_useful_inventory_items(inventory, needed)
        has_useless = len(inventory) > 0 and len(useful) < len(inventory)
        has_some_useful = len(useful) > 0
        needs_space = len(inventory) >= 2 and not needed_types.issubset(set(inventory))
        if has_useless and needs_space and has_some_useful:
            if at_dropoff:
                self._bot_routes.pop(bot_id, None)
                return {"bot": bot_id, "action": "drop_off"}
            move = self._navigate_to_dropoff(bot_id, (bx, by), drop_off_zones)
            if move:
                return {"bot": bot_id, "action": move}
            if self._is_adjacent_to_occupied_dropoff(bot_id, (bx, by), drop_off_zones):
                return {"bot": bot_id, "action": "wait"}

        if len(inventory) >= 3 and len(useful) > 0:
            if at_dropoff:
                self._bot_routes.pop(bot_id, None)
                return {"bot": bot_id, "action": "drop_off"}
            move = self._navigate_to_dropoff(bot_id, (bx, by), drop_off_zones)
            if move:
                return {"bot": bot_id, "action": move}
            if self._is_adjacent_to_occupied_dropoff(bot_id, (bx, by), drop_off_zones):
                return {"bot": bot_id, "action": "wait"}
            return {"bot": bot_id, "action": "wait"}
        
        # Try to collect items for active order (multi-stop: 2-3 items per trip)
        # When only 1 type left, bot 0 is pre-collector and skips to preview collection
        if needed_types and len(inventory) < 3 and not (len(needed) == 1 and bot_id == 0):
            bot_zone = self.zone_manager.get_zone_for_bot(bot_id) if self.zone_manager else None
            assigned_dropoff = self.get_assigned_dropoff(bot_id, (bx, by), drop_off_zones)
            route = self._bot_routes.get(bot_id, [])

            # Prefer global assignment if available
            global_route = getattr(self, "_global_item_assignments", {}).get(bot_id, [])
            item_ids = {it["id"] for it in items}
            if global_route and global_route[0]["id"] in item_ids:
                route = global_route
                self._bot_routes[bot_id] = route
            elif not route or (route and route[0]["id"] not in item_ids):
                route = find_best_multi_item_route(
                    (bx, by), items, needed, bot_zone, assigned_dropoff,
                    self.coordinator, bot_id, inventory, state["bots"],
                    stuck_bot_ids=self._stuck_bot_ids, max_items=3,
                )
                self._bot_routes[bot_id] = route

            target_item = None
            if route:
                target_item = route[0]
                self.coordinator.assign_item(bot_id, target_item["id"])
            if target_item is None:
                target_item = find_best_item_in_zone(
                    (bx, by), items, needed, set(), bot_zone,
                    assigned_dropoff, self.coordinator, bot_id, inventory, state["bots"],
                    stuck_bot_ids=self._stuck_bot_ids,
                )
                if target_item is None:
                    target_item = find_best_item_in_zone(
                        (bx, by), items, needed, set(), None,
                        assigned_dropoff, self.coordinator, bot_id, inventory, state["bots"],
                        stuck_bot_ids=self._stuck_bot_ids,
                    )

            if target_item:
                ix, iy = target_item["position"]
                if abs(bx - ix) + abs(by - iy) == 1:
                    if route and route[0]["id"] == target_item["id"]:
                        self._bot_routes[bot_id] = route[1:]
                    return {"bot": bot_id, "action": "pick_up", "item_id": target_item["id"]}
                move = self._navigate_to_item(bot_id, (bx, by), (ix, iy))
                if move:
                    return {"bot": bot_id, "action": move}
        
        if useful_now:
            if at_dropoff:
                self._bot_routes.pop(bot_id, None)
                return {"bot": bot_id, "action": "drop_off"}
            move = self._navigate_to_dropoff(bot_id, (bx, by), drop_off_zones)
            if move:
                return {"bot": bot_id, "action": move}
            if self._is_adjacent_to_occupied_dropoff(bot_id, (bx, by), drop_off_zones):
                return {"bot": bot_id, "action": "wait"}
        
        # Pre-collect for preview order: when active fully delivered, or when only 1 type left
        # (allow 1 bot as pre-collector to get a head start on next order).
        if len(inventory) < 3 and (
            len(needed) == 0
            or (len(needed) == 1 and bot_id == 0)  # 1 pre-collector when last type in progress
        ):
            preview_types = get_preview_items(orders)
            if preview_types:
                bot_zone = self.zone_manager.get_zone_for_bot(bot_id) if self.zone_manager else None
                assigned_dropoff = self.get_assigned_dropoff(bot_id, (bx, by), drop_off_zones)
                
                target_item = find_best_item_in_zone(
                    (bx, by),
                    items,
                    {},
                    preview_types,
                    bot_zone,
                    assigned_dropoff,
                    self.coordinator,
                    bot_id,
                    inventory,
                    state["bots"],
                    stuck_bot_ids=self._stuck_bot_ids,
                )
                
                if target_item:
                    self.coordinator.assign_item(bot_id, target_item["id"])
                    ix, iy = target_item["position"]
                    
                    if abs(bx - ix) + abs(by - iy) == 1:
                        return {"bot": bot_id, "action": "pick_up", "item_id": target_item["id"]}
                    
                    move = self._navigate_to_item(bot_id, (bx, by), (ix, iy))
                    if move:
                        return {"bot": bot_id, "action": move}
        
        # Full useless inventory: navigate to drop-off (items might match when order changes)
        if len(inventory) >= 3 and not useful_now:
            move = self._navigate_to_dropoff(bot_id, (bx, by), drop_off_zones)
            if move:
                return {"bot": bot_id, "action": move}
        
        # Fast spread (rounds 0-12): spread bots in 4 directions from spawn to reduce startup dead time
        if state["round"] <= 12 and len(inventory) == 0:
            spread_dirs = [(0, -1, "move_up"), (-1, 0, "move_left"), (0, 1, "move_down"), (1, 0, "move_right")]
            preferred_idx = bot_id % 4
            occupied = self.get_occupied_and_blocked(bot_id)
            for i in range(4):
                idx = (preferred_idx + i) % 4
                dx, dy, mv = spread_dirs[idx]
                nx, ny = bx + dx, by + dy
                if 0 <= nx < self.width and 0 <= ny < self.height:
                    cell = (nx, ny)
                    if cell not in self.walls and cell not in self.shelves and cell not in occupied:
                        self.record_move_attempt(bot_id, (bx, by), mv)
                        return {"bot": bot_id, "action": mv}
        
        # Move towards zone center to spread bots across the map
        if self.zone_manager:
            zone = self.zone_manager.get_zone_for_bot(bot_id)
            cx, cy = (zone[0] + zone[2]) // 2, (zone[1] + zone[3]) // 2
            if (bx, by) != (cx, cy):
                occupied = self.get_occupied_and_blocked(bot_id)
                move = get_next_move(
                    (bx, by), (cx, cy),
                    self.walls, self.shelves, occupied, self.width, self.height,
                )
                if not move:
                    move = get_next_move(
                        (bx, by), (cx, cy),
                        self.walls, self.shelves, set(), self.width, self.height,
                    )
                if move:
                    self.record_move_attempt(bot_id, (bx, by), move)
                    return {"bot": bot_id, "action": move}
        
        # Random walk to disperse (direction varies by bot_id)
        occupied = self.get_occupied_and_blocked(bot_id)
        dirs = [(0, -1, "move_up"), (-1, 0, "move_left"), (0, 1, "move_down"), (1, 0, "move_right")]
        start_idx = bot_id % 4
        dirs = dirs[start_idx:] + dirs[:start_idx]
        for dx, dy, mv in dirs:
            nx, ny = bx + dx, by + dy
            if 0 <= nx < self.width and 0 <= ny < self.height:
                cell = (nx, ny)
                if cell not in self.walls and cell not in self.shelves and cell not in occupied:
                    self.record_move_attempt(bot_id, (bx, by), mv)
                    return {"bot": bot_id, "action": mv}
        
        return {"bot": bot_id, "action": "wait"}
    
    def decide_actions(self, state: Dict) -> List[Dict]:
        """
        Decide actions for all bots.
        
        Args:
            state: Full game state
        
        Returns:
            List of action dicts
        """
        # Reset coordinator for this round
        self.coordinator.reset_assignments()
        
        # Update game state
        self.game_state = state
        
        # Discover hidden obstacles from failed moves (permanent additions to self.shelves)
        if state["round"] > 0:
            self.discover_hidden_obstacles(state)
        
        # Cells that failed last round - treat as blocked for pathfinding
        self._blocked_this_round = self.get_blocked_cells_from_failed_moves(state) if state["round"] > 0 else set()
        
        # Track stuck bots (haven't moved in 5+ rounds, or oscillating between 2–3 cells)
        self._stuck_bot_ids = set()
        for bot in state["bots"]:
            bid = bot["id"]
            pos = tuple(bot["position"])
            if self._bot_position_history.get(bid) == pos:
                self._bot_stuck_rounds[bid] = self._bot_stuck_rounds.get(bid, 0) + 1
            else:
                self._bot_stuck_rounds[bid] = 0
            self._bot_position_history[bid] = pos
            if self._bot_stuck_rounds.get(bid, 0) >= 5:
                self._stuck_bot_ids.add(bid)
            # Oscillation detection: last 6 positions have ≤2 unique cells → stuck
            if bid not in self._bot_position_deque:
                self._bot_position_deque[bid] = deque(maxlen=6)
            self._bot_position_deque[bid].append(pos)
            d = self._bot_position_deque[bid]
            if len(d) >= 4 and len(set(d)) <= 2:
                self._stuck_bot_ids.add(bid)
        
        if state["round"] == 0:
            self.update_map_data(state)
        
        # NIGHTMARE: Check zone balance every 50 rounds
        if state["round"] % 50 == 0 and state["round"] > 0:
            if self.check_zone_balance(state):
                print(f"  [REBALANCE] Zones imbalanced at round {state['round']}, adjusting...")
                # Recreate zones with current bot positions in mind
                # For now, just log - full rebalancing could be added later
        
        # Accumulate shelf positions: shelves are permanent physical obstacles
        # even after items are picked up. Only ADD new positions, never remove.
        drop_off_set = set(tuple(z) for z in state.get("drop_off_zones", [state["drop_off"]]))
        for item in state["items"]:
            pos = tuple(item["position"])
            if pos not in drop_off_set:
                self.shelves.add(pos)
        
        # Get active order to calculate needed items for sorting
        active_order = next((o for o in state["orders"] if o.get("status") == "active" and not o["complete"]), None)
        needed_global = calculate_needed_items(active_order) if active_order else {}
        # NOTE: Do NOT adjust needed_global for in-transit here — it's used for delivery bot
        # selection and must reflect raw order needs. Per-bot in-transit adjustment happens
        # inside find_best_item_in_zone() to prevent over-collection.
        
        # Delivery token: assign one bot per drop-off zone (up to len(drop_off_zones) bots)
        # Pick the bot with the most useful items for each zone, breaking ties by distance to that zone.
        drop_off_zones_cur = state.get("drop_off_zones", [state["drop_off"]])
        delivering = [b for b in state["bots"] if get_useful_inventory_items(b["inventory"], needed_global)]
        
        self._delivery_bot_ids = {}
        assigned_bots = set()
        
        for zone_idx, zone_pos in enumerate(drop_off_zones_cur):
            zone_tuple = tuple(zone_pos)
            # Find best bot for this zone from unassigned bots
            best_bot = None
            best_score = (-1, float('inf'))
            
            for bot in delivering:
                if bot["id"] in assigned_bots:
                    continue
                useful_count = len(get_useful_inventory_items(bot["inventory"], needed_global))
                dist = abs(bot["position"][0] - zone_tuple[0]) + abs(bot["position"][1] - zone_tuple[1])
                score = (useful_count, -dist)
                if score > best_score:
                    best_score = score
                    best_bot = bot
            
            if best_bot:
                self._delivery_bot_ids[zone_idx] = best_bot["id"]
                assigned_bots.add(best_bot["id"])
        
        # Sort bots: order-completing first, then delivery bots by zone, then others
        delivery_bot_set = set(self._delivery_bot_ids.values())
        bots_sorted = sorted(
            state["bots"],
            key=lambda b: (
                0 if (needed_global and would_complete_order(b, needed_global)) else 1,
                0 if b["id"] in delivery_bot_set else 1,
                min((idx for idx, bid in self._delivery_bot_ids.items() if bid == b["id"]), default=999),
            ),
        )

        # Global task assignment: assign items to bots to minimize total travel
        self._global_item_assignments = {}
        if active_order and needed_global:
            self._global_item_assignments = assign_items_globally(
                state["bots"], state["items"], needed_global,
                drop_off_zones_cur, active_order, stuck_bot_ids=self._stuck_bot_ids,
            )
            for bid, route in self._global_item_assignments.items():
                if route:
                    self.coordinator.assign_item(bid, route[0]["id"])
                    for item in route[1:]:
                        self.coordinator.add_targeted(item["id"])

        actions = []
        self._planned_bot_positions = {}
        for bot in bots_sorted:
            action = self.decide_bot_action(bot, state)
            actions.append(action)
            # Collision prediction: record where this bot will be next round
            if action.get("action") in ("move_up", "move_down", "move_left", "move_right"):
                dest = self.get_destination_cell(tuple(bot["position"]), action["action"])
                if dest:
                    self._planned_bot_positions[bot["id"]] = dest
        
        self._prev_round_positions = set(tuple(b["position"]) for b in state["bots"])
        
        return actions
    
    async def play(self):
        """Main game loop - connect to WebSocket and play."""
        print(f"Connecting to {self.ws_url}...")
        
        # Create SSL context that doesn't verify certificates (for development)
        ssl_context = ssl.create_default_context()
        ssl_context.check_hostname = False
        ssl_context.verify_mode = ssl.CERT_NONE
        
        try:
            async with websockets.connect(self.ws_url, ssl=ssl_context) as ws:
                print("Connected! Waiting for game state...")
                
                async for message in ws:
                    data = json.loads(message)
                    
                    if data["type"] == "game_over":
                        print(f"\n{'='*60}")
                        print(f"GAME OVER!")
                        print(f"{'='*60}")
                        print(f"Final Score: {data['score']}")
                        print(f"Rounds Used: {data['rounds_used']}")
                        print(f"Items Delivered: {data['items_delivered']}")
                        print(f"Orders Completed: {data['orders_completed']}")
                        print(f"{'='*60}")
                        break
                    
                    if data["type"] == "game_state":
                        round_num = data["round"]
                        current_score = data["score"]
                        
                        # Print round info
                        if round_num % 10 == 0 or round_num < 5:
                            print(f"Round {round_num}/{data['max_rounds']} | Score: {current_score}")
                            
                            # Nightmare-specific diagnostics
                            if len(data.get("drop_off_zones", [])) >= 3:
                                # Count delivery bots (should be up to 3)
                                delivery_count = len(self._delivery_bot_ids)
                                
                                # Count bots with full inventory not delivering (stuck bots)
                                stuck_bots = [b for b in data["bots"] 
                                              if len(b["inventory"]) >= 3 
                                              and b["id"] not in self._delivery_bot_ids.values()]
                                stuck_count = len(stuck_bots)
                                
                                # Count bots near each drop-off zone (within 5 cells)
                                zone_distribution = {}
                                for i, zone in enumerate(data["drop_off_zones"]):
                                    nearby = sum(1 for b in data["bots"] 
                                                if abs(b["position"][0] - zone[0]) + abs(b["position"][1] - zone[1]) <= 5)
                                    zone_distribution[f"Zone{i}"] = nearby
                                
                                # Items delivered per round (efficiency)
                                items_per_round = data["score"] / max(round_num, 1)
                                
                                # Active order info
                                active_order = next((o for o in data["orders"] if o.get("status") == "active" and not o["complete"]), None)
                                order_info = ""
                                if active_order:
                                    needed = calculate_needed_items(active_order)
                                    order_info = f" | Order needs: {needed}"
                                
                                print(f"  [NIGHTMARE] Delivering: {delivery_count}/3 | Stuck: {stuck_count}/20{order_info}")
                                print(f"  [NIGHTMARE] Zone dist: {zone_distribution}")
                                print(f"  [NIGHTMARE] Efficiency: {items_per_round:.2f} items/round")
                            
                            # Debug: show bot positions and actions
                            if round_num < 5 or round_num % 50 == 0:
                                for bot in data["bots"]:
                                    print(f"  Bot {bot['id']}: pos={bot['position']}, inv={bot['inventory']}")
                        
                        # Decide actions
                        actions = self.decide_actions(data)
                        
                        # Debug: print actions occasionally
                        if round_num < 5 or round_num % 50 == 0:
                            for action in actions:
                                print(f"  → Bot {action['bot']}: {action['action']}")
                        
                        # Send response
                        await ws.send(json.dumps({"actions": actions}))
        
        except websockets.exceptions.WebSocketException as e:
            print(f"WebSocket error: {e}")
            sys.exit(1)
        except KeyboardInterrupt:
            print("\nInterrupted by user")
            sys.exit(0)


def main():
    """Main entry point."""
    if len(sys.argv) != 2:
        print("Usage: python bot.py <websocket_url>")
        print("\nExample:")
        print('  python bot.py "wss://game-dev.ainm.no/ws?token=YOUR_TOKEN"')
        print("\nGet a token by clicking 'Play' on a map at https://dev.ainm.no/challenge")
        sys.exit(1)
    
    ws_url = sys.argv[1]
    
    if not ws_url.startswith("wss://"):
        print("Error: WebSocket URL must start with wss://")
        sys.exit(1)
    
    bot = GroceryBot(ws_url)
    
    try:
        asyncio.run(bot.play())
    except KeyboardInterrupt:
        print("\nShutting down...")


if __name__ == "__main__":
    main()
