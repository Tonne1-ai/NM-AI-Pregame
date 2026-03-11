#!/usr/bin/env python3
"""
NM i AI 2026 - Grocery Bot Challenge
Main WebSocket client and game loop.
"""

import argparse
import asyncio
import json
import os
import ssl
import sys
import time
from collections import deque
from typing import Dict, List, Optional, Set, Tuple, Union

import websockets

# #region agent log
def _dbg(loc: str, msg: str, data: dict, hid: str = ""):
    try:
        with open("/Users/tonne/NM-AI-Pregame/.cursor/debug-c8f63b.log", "a") as f:
            f.write(json.dumps({"id": f"log_{int(time.time()*1000)}", "timestamp": int(time.time()*1000), "location": loc, "message": msg, "data": data, "hypothesisId": hid}) + "\n")
    except Exception:
        pass
# #endregion

# Plan "Mot 1000 poeng": global tildeling kan slås på igjen for Fas 3.3
USE_GLOBAL_ASSIGNMENT = True
# Fas 1.2: False = zone first, multi-stop fallback. Fas 3.1: True = multi-stop primary (without global).
USE_MULTISTOP_PRIMARY = True

from pathfinding import get_move_towards_adjacent, get_next_move, bfs_distances_from_source, find_adjacent_walkable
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

    def __init__(
        self,
        ws_url: str,
        mappo_model_path: Optional[str] = None,
        imitation_model_path: Optional[str] = None,
    ):
        self.ws_url = ws_url
        self._mappo_policy = None
        self._imitation_policy = None

        if imitation_model_path and os.path.exists(imitation_model_path):
            try:
                from imitation_policy import ImitationPolicy
                self._imitation_policy = ImitationPolicy(imitation_model_path)
                print(f"Using imitation policy: {imitation_model_path}")
            except Exception as e:
                print(f"Imitation load failed ({e}), using heuristic")

        if mappo_model_path and os.path.exists(mappo_model_path):
            try:
                from mappo_policy import MAPPOPolicy
                self._mappo_policy = MAPPOPolicy(mappo_model_path)
                print(f"Using MAPPO policy: {mappo_model_path}")
            except Exception as e:
                print(f"MAPPO load failed ({e}), using heuristic")
        self.coordinator = BotCoordinator()
        self.zone_manager: Optional[ZoneManager] = None
        self.game_state: Optional[Dict] = None
        
        # Cached map data
        self.walls: Set[Tuple[int, int]] = set()
        self.shelves: Set[Tuple[int, int]] = set()
        self.width: int = 0
        self.height: int = 0
        # Multiple delivery bots - one per drop-off zone to avoid corridor deadlock
        self._delivery_bot_ids: Dict[int, Union[int, List[int]]] = {}  # zone_idx -> bot_id or list[bot_id] (2 per zone for Nightmare)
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
        # Precomputed from BFS at round 0 (map-optimized)
        self._dist_from_dropoff: List[Dict[Tuple[int, int], int]] = []
        self._best_dropoff_per_cell: Dict[Tuple[int, int], Tuple[int, int]] = {}  # pos -> (dropoff_idx, dist)
        self._shelf_to_dropoff_dist: Dict[Tuple[int, int], int] = {}
        self._spawn_pos: Optional[Tuple[int, int]] = None
    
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

            # Precompute BFS distances from each drop-off for map-optimized routing
            drop_off_zones_list = state.get("drop_off_zones") or ([state["drop_off"]] if state.get("drop_off") else [])
            self._dist_from_dropoff = []
            for dz in drop_off_zones_list:
                self._dist_from_dropoff.append(
                    bfs_distances_from_source(
                        tuple(dz), self.walls, self.shelves, self.width, self.height
                    )
                )
            all_reachable = set()
            for d in self._dist_from_dropoff:
                all_reachable.update(d.keys())
            self._best_dropoff_per_cell = {}
            for pos in all_reachable:
                if pos in self.shelves:
                    continue
                best_idx = min(
                    range(len(self._dist_from_dropoff)),
                    key=lambda i: self._dist_from_dropoff[i].get(pos, float("inf")),
                )
                dist = self._dist_from_dropoff[best_idx][pos]
                self._best_dropoff_per_cell[pos] = (best_idx, dist)
            self._shelf_to_dropoff_dist = {}
            for shelf in self.shelves:
                adj = find_adjacent_walkable(shelf, self.walls, self.shelves, self.width, self.height)
                best_dist = float("inf")
                for a in adj:
                    for i, d in enumerate(self._dist_from_dropoff):
                        if a in d:
                            best_dist = min(best_dist, d[a] + 1)
                            break
                if best_dist != float("inf"):
                    self._shelf_to_dropoff_dist[shelf] = int(best_dist)
            if state.get("bots"):
                self._spawn_pos = tuple(state["bots"][0]["position"])
            # Precompute cell openness (number of walkable neighbors) for idle bot positioning
            self._cell_openness = {}
            for x in range(self.width):
                for y in range(self.height):
                    pos = (x, y)
                    if pos in self.walls or pos in self.shelves:
                        continue
                    count = sum(
                        1 for dx, dy in [(0, -1), (0, 1), (-1, 0), (1, 0)]
                        if (0 <= x + dx < self.width and 0 <= y + dy < self.height
                            and (x + dx, y + dy) not in self.walls
                            and (x + dx, y + dy) not in self.shelves)
                    )
                    self._cell_openness[pos] = count
    
    def get_occupied_positions(self, exclude_bot_id: int) -> Set[Tuple[int, int]]:
        """Get positions occupied by other bots (current positions only; collision prediction disabled in Fas 1.3)."""
        if not self.game_state:
            return set()
        occupied = set()
        for bot in self.game_state["bots"]:
            if bot["id"] != exclude_bot_id:
                occupied.add(tuple(bot["position"]))
        return occupied

    def get_occupied_and_blocked(self, exclude_bot_id: int) -> Set[Tuple[int, int]]:
        """Occupied positions + cells that failed to move into last round + predicted next positions (collision prediction)."""
        occupied = self.get_occupied_positions(exclude_bot_id)
        blocked = getattr(self, "_blocked_this_round", set())
        # Include planned next positions of other bots (collision prediction)
        planned = getattr(self, "_planned_bot_positions", {})
        for bid, pos in planned.items():
            if bid != exclude_bot_id and pos is not None:
                occupied.add(pos)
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
                             drop_off_zones: List[List[int]],
                             ignore_occupied: bool = False,
                             preferred_zone: Optional[Tuple[int, int]] = None) -> Optional[str]:
        """Find path to any reachable drop-off zone. Use assigned zone first (Del 1), else preferred_zone (Del 3), else nearest.
        When adjacent to an occupied zone, try other zones instead of waiting.
        When ignore_occupied: path through other bots, but never step onto occupied drop-offs (avoids collision)."""
        bx, by = bot_pos
        occupied = set() if ignore_occupied else self.get_occupied_and_blocked(bot_id)
        if ignore_occupied:
            occ = self.get_occupied_positions(bot_id)
            for dz in drop_off_zones:
                if tuple(dz) in occ:
                    occupied.add(tuple(dz))
        # Build targets: exclude zones where we're adjacent AND occupied
        adjacent_occupied = set()
        if not ignore_occupied and self._is_adjacent_to_occupied_dropoff(bot_id, bot_pos, drop_off_zones):
            occ = self.get_occupied_positions(bot_id)
            for dz in drop_off_zones:
                zx, zy = dz[0], dz[1]
                if abs(bx - zx) + abs(by - zy) == 1 and (zx, zy) in occ:
                    adjacent_occupied.add(tuple(dz))
        targets = [tuple(dz) for dz in drop_off_zones if tuple(dz) not in adjacent_occupied]
        if ignore_occupied and occupied:
            targets = [z for z in targets if z not in occupied]
        if not targets:
            targets = [tuple(dz) for dz in drop_off_zones if not ignore_occupied or tuple(dz) not in occupied]
        if not targets:
            targets = [tuple(dz) for dz in drop_off_zones]
        # Del 1: Use zone assignment for delivery bots – put assigned zone first. Del 3: else preferred_zone.
        assigned_zone = None
        for zone_idx, bids in self._delivery_bot_ids.items():
            if isinstance(bids, list) and bot_id in bids:
                assigned_zone = tuple(drop_off_zones[zone_idx])
                break
            elif bids == bot_id:
                assigned_zone = tuple(drop_off_zones[zone_idx])
                break
        if assigned_zone and assigned_zone in targets:
            targets = [assigned_zone] + [z for z in targets if z != assigned_zone]
        elif preferred_zone and preferred_zone in targets:
            targets = [preferred_zone] + [z for z in targets if z != preferred_zone]
        else:
            targets = sorted(targets, key=lambda z: abs(bot_pos[0] - z[0]) + abs(bot_pos[1] - z[1]))
        for target in targets:
            move = get_next_move(bot_pos, target, self.walls, self.shelves, occupied,
                                self.width, self.height)
            if move:
                self.record_move_attempt(bot_id, bot_pos, move)
                return move
        # Retry ignoring all occupied (push through) but never onto occupied drop-offs
        blocked_for_final = occupied if ignore_occupied else set()
        for target in targets:
            move = get_next_move(bot_pos, target, self.walls, self.shelves, blocked_for_final,
                                self.width, self.height)
            if move:
                self.record_move_attempt(bot_id, bot_pos, move)
                return move
        return None
    
    def _navigate_to(
        self,
        bot_id: int,
        start: Tuple[int, int],
        target: Tuple[int, int],
        *,
        ignore_occupied: bool = False,
        fallback_ignore: bool = True,
    ) -> Optional[str]:
        """Navigate one step toward target. Uses A* with optional fallback ignoring other bots."""
        occupied = set() if ignore_occupied else self.get_occupied_and_blocked(bot_id)
        move = get_next_move(start, target, self.walls, self.shelves, occupied, self.width, self.height)
        if not move and fallback_ignore and not ignore_occupied:
            move = get_next_move(start, target, self.walls, self.shelves, set(), self.width, self.height)
        if move:
            self.record_move_attempt(bot_id, start, move)
        return move
    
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
                             drop_off_zones: List[List[int]],
                             order_completing: bool = False) -> Tuple[int, int]:
        """
        Get assigned drop-off zone for a bot.
        Uses precomputed best drop-off per cell when available; else distance + congestion.
        When order_completing: prefer nearest zone by distance (speed over congestion).
        """
        if len(drop_off_zones) == 1:
            return tuple(drop_off_zones[0])

        # Order-completing: nearest zone wins (avoid long detour when we have last items)
        if order_completing:
            best = tuple(drop_off_zones[0])
            best_d = abs(bot_pos[0] - best[0]) + abs(bot_pos[1] - best[1])
            for dz in drop_off_zones:
                d = abs(bot_pos[0] - dz[0]) + abs(bot_pos[1] - dz[1])
                if d < best_d:
                    best_d = d
                    best = tuple(dz)
            return best

        bot_pos_t = tuple(bot_pos)
        # Count congestion for all zones (Del 4: adjacent = waiting in queue, weight +4)
        zone_congestion = [0] * len(drop_off_zones)
        if self.game_state:
            for bot in self.game_state["bots"]:
                bx, by = bot["position"][0], bot["position"][1]
                for i, zone in enumerate(drop_off_zones):
                    zx, zy = zone[0], zone[1]
                    if [bx, by] == zone:
                        zone_congestion[i] += 6
                    elif abs(bx - zx) + abs(by - zy) == 1:
                        zone_congestion[i] += 4  # Adjacent = waiting in queue
                    elif abs(bx - zx) + abs(by - zy) <= 3:
                        zone_congestion[i] += 2

        # Precomputed best drop-off: use it if congestion is acceptable
        if self._best_dropoff_per_cell and bot_pos_t in self._best_dropoff_per_cell:
            precomputed_idx, _ = self._best_dropoff_per_cell[bot_pos_t]
            if precomputed_idx < len(drop_off_zones) and zone_congestion[precomputed_idx] < 12:
                return tuple(drop_off_zones[precomputed_idx])

        # Zone-to-drop-off for 3 zones: x-based preference (map-optimized)
        if len(drop_off_zones) == 3:
            sorted_zones = sorted(drop_off_zones, key=lambda z: z[0])
            x = bot_pos[0]
            if x < 8:
                preferred_idx = 0
            elif x < 21:
                preferred_idx = 1
            else:
                preferred_idx = 2
            preferred_zone = sorted_zones[preferred_idx]
            idx_in_original = drop_off_zones.index(preferred_zone)
            if zone_congestion[idx_in_original] < 12:
                return tuple(preferred_zone)

        # Fallback: score by distance + congestion
        best_score = float('inf')
        best_zone = drop_off_zones[0]
        for i, zone in enumerate(drop_off_zones):
            dist = abs(bot_pos[0] - zone[0]) + abs(bot_pos[1] - zone[1])
            congestion_penalty = zone_congestion[i] * 10
            congestion_cap = max(dist * 2, 15)
            score = dist + min(congestion_penalty, congestion_cap)
            if len(drop_off_zones) >= 3 and i == (bot_id % len(drop_off_zones)):
                score -= 0.5
            if score < best_score:
                best_score = score
                best_zone = zone
        return tuple(best_zone)
    
    def check_zone_balance(self, state: Dict) -> bool:
        """
        Check if bots are balanced across zones in Nightmare mode.
        Returns True if rebalancing is needed.
        Logs detailed zone distribution for debugging.
        """
        drop_off_zones = state.get("drop_off_zones", [])
        if len(drop_off_zones) < 3:
            return False  # Only for Nightmare
        
        if not self.zone_manager or len(self.zone_manager.zones) < 3:
            return False
        
        # Count bots per zone (by zone assignment: bot_id % num_zones)
        zone_counts = [0] * len(self.zone_manager.zones)
        for bot in state["bots"]:
            bot_zone_idx = bot["id"] % len(self.zone_manager.zones)
            zone_counts[bot_zone_idx] += 1
        
        # Detailed logging for Nightmare diagnostics
        max_c, min_c = max(zone_counts), min(zone_counts)
        print(f"  [ZONE_BALANCE] round={state['round']} zone_counts={zone_counts} max-min={max_c - min_c}")
        
        # Check if imbalance > 6 bots
        return max_c - min_c > 6
    
    def _compute_bot_priorities(
        self,
        state: Dict,
        needed: Dict,
        active_order: Optional[Dict],
        drop_off_zones: List,
    ) -> Dict[int, int]:
        """Compute priority per bot: P0=order-completing, P1=delivering, P2=collecting, P3=empty fetching, P4=no task."""
        priorities: Dict[int, int] = {}
        for bot in state["bots"]:
            bid = bot["id"]
            inv = bot.get("inventory", [])
            if not active_order or not needed:
                priorities[bid] = 4
            elif would_complete_order(bot, needed):
                priorities[bid] = 0
            elif get_useful_inventory_items(inv, needed) and should_deliver(bot, active_order, drop_off_zones):
                priorities[bid] = 1
            elif inv:
                priorities[bid] = 2
            else:
                priorities[bid] = 3
        return priorities
    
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
        
        # At drop-off with useless inventory (or empty): move away to free slot for bots with useful items.
        # Empty inventory: we're blocking - always try to move away so collectors can deliver.
        # Nightmare: orders need 4-6 types; no single bot completes order. Must free zones for ANY bot with useful items.
        if at_dropoff and not useful_now:
            others_with_useful = any(
                get_useful_inventory_items(b["inventory"], needed)
                for b in state["bots"] if b["id"] != bot_id
            )
            # Always try to move away if others have useful items, OR if we have empty inventory (we're blocking collectors)
            if others_with_useful or len(inventory) == 0:
                occupied = self.get_occupied_and_blocked(bot_id)
                for dx, dy, move in [(0, -1, "move_up"), (0, 1, "move_down"), (-1, 0, "move_left"), (1, 0, "move_right")]:
                    nx, ny = bx + dx, by + dy
                    if 0 <= nx < self.width and 0 <= ny < self.height:
                        cell = (nx, ny)
                        if cell not in self.walls and cell not in self.shelves and cell not in occupied:
                            self._bot_routes.pop(bot_id, None)
                            self.record_move_attempt(bot_id, (bx, by), move)
                            return {"bot": bot_id, "action": move}
                # No adjacent free cell: try pathfinding with ignore_occupied to any walkable cell to free drop-off faster
                drop_off_set = set(tuple(z) for z in drop_off_zones)
                for dx, dy, move in [(0, -1, "move_up"), (0, 1, "move_down"), (-1, 0, "move_left"), (1, 0, "move_right")]:
                    nx, ny = bx + dx, by + dy
                    if 0 <= nx < self.width and 0 <= ny < self.height:
                        cell = (nx, ny)
                        if cell not in self.walls and cell not in self.shelves and cell not in drop_off_set:
                            self._bot_routes.pop(bot_id, None)
                            self.record_move_attempt(bot_id, (bx, by), move)
                            return {"bot": bot_id, "action": move}
            # Could not move; only drop_off if we have items (might match when order changes)
            if len(inventory) > 0:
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
            # No free adjacent: try any adjacent non-drop-off (ignore_occupied) to free the slot
            drop_off_set = set(tuple(z) for z in drop_off_zones)
            for dx, dy, move in [(0, -1, "move_up"), (0, 1, "move_down"), (-1, 0, "move_left"), (1, 0, "move_right")]:
                nx, ny = bx + dx, by + dy
                if 0 <= nx < self.width and 0 <= ny < self.height:
                    cell = (nx, ny)
                    if cell not in self.walls and cell not in self.shelves and cell not in drop_off_set:
                        self.record_move_attempt(bot_id, (bx, by), move)
                        return {"bot": bot_id, "action": move}
        
        # On drop-off with useful items: always drop_off, never return a move.
        if at_dropoff and useful_now:
            self._bot_routes.pop(bot_id, None)
            return {"bot": bot_id, "action": "drop_off"}
        
        # Stuck escape: if we haven't moved in N rounds and we're not on drop-off with useful items,
        # try moving to any free adjacent cell to break deadlocks.
        # When useful_now: prefer direction that minimizes distance to nearest drop-off.
        if bot_id in self._stuck_bot_ids and not (at_dropoff and useful_now):
            occupied = self.get_occupied_and_blocked(bot_id)
            if useful_now:
                best_move = None
                best_dist = float('inf')
                for dx, dy, mv in [(0, -1, "move_up"), (0, 1, "move_down"), (-1, 0, "move_left"), (1, 0, "move_right")]:
                    nx, ny = bx + dx, by + dy
                    if 0 <= nx < self.width and 0 <= ny < self.height:
                        cell = (nx, ny)
                        if cell not in self.walls and cell not in self.shelves and cell not in occupied:
                            d = min(abs(nx - dz[0]) + abs(ny - dz[1]) for dz in drop_off_zones)
                            if d < best_dist:
                                best_dist = d
                                best_move = mv
                if best_move:
                    self.record_move_attempt(bot_id, (bx, by), best_move)
                    return {"bot": bot_id, "action": best_move}
            else:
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
        
        # Proaktiv yield: flytt ut av veien for høyere-prioritert bot som planlegger å flytte hit
        own_priority = getattr(self, "_bot_priorities", {}).get(bot_id, 4)
        if own_priority >= 3:
            planned = getattr(self, "_planned_bot_positions", {})
            for other_bid, planned_pos in planned.items():
                other_priority = getattr(self, "_bot_priorities", {}).get(other_bid, 4)
                if other_priority < own_priority and planned_pos == (bx, by):
                    occupied = self.get_occupied_and_blocked(bot_id)
                    drop_off_set = set(tuple(z) for z in drop_off_zones)
                    for dx, dy, mv in [(0, -1, "move_up"), (0, 1, "move_down"), (-1, 0, "move_left"), (1, 0, "move_right")]:
                        nx, ny = bx + dx, by + dy
                        cell = (nx, ny)
                        if (0 <= nx < self.width and 0 <= ny < self.height
                                and cell not in self.walls and cell not in self.shelves
                                and cell not in occupied and cell not in drop_off_set):
                            self.record_move_attempt(bot_id, (bx, by), mv)
                            return {"bot": bot_id, "action": mv}
                    break
        
        if should_deliver(bot, active_order, drop_off_zones):
            if at_dropoff:
                self._bot_routes.pop(bot_id, None)
                return {"bot": bot_id, "action": "drop_off"}
            preferred = self.get_assigned_dropoff(bot_id, (bx, by), drop_off_zones, order_completing=would_complete_order(bot, needed))
            # Order-completing bots: try ignore_occupied first to push through to drop-off faster
            if would_complete_order(bot, needed):
                move = self._navigate_to_dropoff(bot_id, (bx, by), drop_off_zones, ignore_occupied=True, preferred_zone=preferred)
                if move:
                    return {"bot": bot_id, "action": move}
            delivering_count = sum(1 for b in state["bots"] if get_useful_inventory_items(b["inventory"], needed))
            if delivering_count > 6:
                move = self._navigate_to_dropoff(bot_id, (bx, by), drop_off_zones, ignore_occupied=True, preferred_zone=preferred)
            else:
                move = self._navigate_to_dropoff(bot_id, (bx, by), drop_off_zones, preferred_zone=preferred)
            # Last 1-2 item types: try ignore_occupied even when not stuck (push through to other zones)
            if not move and (bot_id in self._stuck_bot_ids or len(needed) <= 2) and useful_now:
                move = self._navigate_to_dropoff(bot_id, (bx, by), drop_off_zones, ignore_occupied=True, preferred_zone=preferred)
            if move:
                return {"bot": bot_id, "action": move}
            if self._is_adjacent_to_occupied_dropoff(bot_id, (bx, by), drop_off_zones):
                move = self._navigate_to_dropoff(bot_id, (bx, by), drop_off_zones, ignore_occupied=True, preferred_zone=preferred)
                if move:
                    return {"bot": bot_id, "action": move}
                return {"bot": bot_id, "action": "wait"}
        
        useful = get_useful_inventory_items(inventory, needed)
        has_useless = len(inventory) > 0 and len(useful) < len(inventory)
        has_some_useful = len(useful) > 0
        needs_space = len(inventory) >= 2 and not needed_types.issubset(set(inventory))
        if has_useless and needs_space and has_some_useful:
            if at_dropoff:
                self._bot_routes.pop(bot_id, None)
                return {"bot": bot_id, "action": "drop_off"}
            preferred = self.get_assigned_dropoff(bot_id, (bx, by), drop_off_zones, order_completing=would_complete_order(bot, needed))
            if would_complete_order(bot, needed):
                move = self._navigate_to_dropoff(bot_id, (bx, by), drop_off_zones, ignore_occupied=True, preferred_zone=preferred)
                if move:
                    return {"bot": bot_id, "action": move}
            move = self._navigate_to_dropoff(bot_id, (bx, by), drop_off_zones, preferred_zone=preferred)
            if not move and (bot_id in self._stuck_bot_ids or len(needed) <= 2) and useful_now:
                move = self._navigate_to_dropoff(bot_id, (bx, by), drop_off_zones, ignore_occupied=True, preferred_zone=preferred)
            if move:
                return {"bot": bot_id, "action": move}
            if self._is_adjacent_to_occupied_dropoff(bot_id, (bx, by), drop_off_zones):
                move = self._navigate_to_dropoff(bot_id, (bx, by), drop_off_zones, ignore_occupied=True, preferred_zone=preferred)
                if move:
                    return {"bot": bot_id, "action": move}
                return {"bot": bot_id, "action": "wait"}

        if len(inventory) >= 3 and len(useful) > 0:
            if at_dropoff:
                self._bot_routes.pop(bot_id, None)
                return {"bot": bot_id, "action": "drop_off"}
            preferred = self.get_assigned_dropoff(bot_id, (bx, by), drop_off_zones, order_completing=would_complete_order(bot, needed))
            if would_complete_order(bot, needed):
                move = self._navigate_to_dropoff(bot_id, (bx, by), drop_off_zones, ignore_occupied=True, preferred_zone=preferred)
                if move:
                    return {"bot": bot_id, "action": move}
            move = self._navigate_to_dropoff(bot_id, (bx, by), drop_off_zones, preferred_zone=preferred)
            if not move and (bot_id in self._stuck_bot_ids or len(needed) <= 2) and useful_now:
                move = self._navigate_to_dropoff(bot_id, (bx, by), drop_off_zones, ignore_occupied=True, preferred_zone=preferred)
            if move:
                return {"bot": bot_id, "action": move}
            if self._is_adjacent_to_occupied_dropoff(bot_id, (bx, by), drop_off_zones):
                move = self._navigate_to_dropoff(bot_id, (bx, by), drop_off_zones, ignore_occupied=True, preferred_zone=preferred)
                if move:
                    return {"bot": bot_id, "action": move}
                return {"bot": bot_id, "action": "wait"}
            return {"bot": bot_id, "action": "wait"}
        
        # Try to collect items for active order (zone first or multi-stop per USE_MULTISTOP_PRIMARY)
        if needed_types and len(inventory) < 3:
            # When 1 type left: search whole map (cross-zone) so we don't block on last item in other zone
            bot_zone = None if len(needed) == 1 else (self.zone_manager.get_zone_for_bot(bot_id) if self.zone_manager else None)
            assigned_dropoff = self.get_assigned_dropoff(bot_id, (bx, by), drop_off_zones)
            route = self._bot_routes.get(bot_id, [])
            item_ids = {it["id"] for it in items}

            if USE_MULTISTOP_PRIMARY:
                # Multi-stop primary: prefer global route, then existing route, then find_best_multi_item_route
                global_route = (
                    getattr(self, "_global_item_assignments", {}).get(bot_id, [])
                    if USE_GLOBAL_ASSIGNMENT else []
                )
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
            else:
                # Zone first (Fas 1.2): only use multi-stop when find_best_item_in_zone returns None
                route = []

            target_item = None
            if USE_MULTISTOP_PRIMARY and route:
                target_item = route[0]
                self.coordinator.assign_item(bot_id, target_item["id"])
            if target_item is None:
                target_item = find_best_item_in_zone(
                    (bx, by), items, needed, set(), bot_zone,
                    assigned_dropoff, self.coordinator, bot_id, inventory, state["bots"],
                    stuck_bot_ids=self._stuck_bot_ids,
                    num_drop_off_zones=len(drop_off_zones),
                    shelf_to_dropoff_dist=getattr(self, "_shelf_to_dropoff_dist", None),
                )
                if target_item is None:
                    target_item = find_best_item_in_zone(
                        (bx, by), items, needed, set(), None,
                        assigned_dropoff, self.coordinator, bot_id, inventory, state["bots"],
                        stuck_bot_ids=self._stuck_bot_ids,
                        num_drop_off_zones=len(drop_off_zones),
                        shelf_to_dropoff_dist=getattr(self, "_shelf_to_dropoff_dist", None),
                    )
                # Fallback: multi-stop route when zone had nothing
                if target_item is None and not USE_MULTISTOP_PRIMARY:
                    route = find_best_multi_item_route(
                        (bx, by), items, needed, bot_zone, assigned_dropoff,
                        self.coordinator, bot_id, inventory, state["bots"],
                        stuck_bot_ids=self._stuck_bot_ids, max_items=3,
                    )
                    self._bot_routes[bot_id] = route
                    if route:
                        target_item = route[0]
                        self.coordinator.assign_item(bot_id, target_item["id"])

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
            preferred = self.get_assigned_dropoff(bot_id, (bx, by), drop_off_zones, order_completing=would_complete_order(bot, needed))
            if would_complete_order(bot, needed):
                move = self._navigate_to_dropoff(bot_id, (bx, by), drop_off_zones, ignore_occupied=True, preferred_zone=preferred)
                if move:
                    return {"bot": bot_id, "action": move}
            # When many bots have useful inventory (>6), use ignore_occupied to reduce queue congestion
            delivering_count = sum(1 for b in state["bots"] if get_useful_inventory_items(b["inventory"], needed))
            if delivering_count > 6:
                move = self._navigate_to_dropoff(bot_id, (bx, by), drop_off_zones, ignore_occupied=True, preferred_zone=preferred)
            else:
                move = self._navigate_to_dropoff(bot_id, (bx, by), drop_off_zones, preferred_zone=preferred)
            if not move and (bot_id in self._stuck_bot_ids or len(needed) <= 2):
                move = self._navigate_to_dropoff(bot_id, (bx, by), drop_off_zones, ignore_occupied=True, preferred_zone=preferred)
            if move:
                return {"bot": bot_id, "action": move}
            if self._is_adjacent_to_occupied_dropoff(bot_id, (bx, by), drop_off_zones):
                move = self._navigate_to_dropoff(bot_id, (bx, by), drop_off_zones, ignore_occupied=True, preferred_zone=preferred)
                if move:
                    return {"bot": bot_id, "action": move}
                return {"bot": bot_id, "action": "wait"}
        
        # Pre-collect for preview order. Nightmare: only when 1 type left so all bots focus on active order until then
        pre_pick_threshold = 0 if len(drop_off_zones) < 3 else 1
        if len(needed) <= pre_pick_threshold and len(inventory) < 3:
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
                    num_drop_off_zones=len(drop_off_zones),
                    shelf_to_dropoff_dist=getattr(self, "_shelf_to_dropoff_dist", None),
                )
                
                if target_item:
                    self.coordinator.assign_item(bot_id, target_item["id"])
                    ix, iy = target_item["position"]
                    
                    if abs(bx - ix) + abs(by - iy) == 1:
                        return {"bot": bot_id, "action": "pick_up", "item_id": target_item["id"]}
                    
                    move = self._navigate_to_item(bot_id, (bx, by), (ix, iy))
                    if move:
                        return {"bot": bot_id, "action": move}
        
        # Full useless inventory: navigate to drop-off (items might match when order changes).
        # Nightmare: skip if others have useful items - we'd block them. Stay away until order changes.
        if len(inventory) >= 3 and not useful_now:
            others_with_useful = any(
                get_useful_inventory_items(b["inventory"], needed)
                for b in state["bots"] if b["id"] != bot_id
            )
            if not others_with_useful:
                preferred = self.get_assigned_dropoff(bot_id, (bx, by), drop_off_zones)
                move = self._navigate_to_dropoff(bot_id, (bx, by), drop_off_zones, preferred_zone=preferred)
                if move:
                    return {"bot": bot_id, "action": move}
        
        # Fast spread: Nightmare (3 zones) use 5 rounds for faster switch to collection; else 25.
        spread_rounds = 5 if len(drop_off_zones) >= 3 else 25
        if state["round"] <= spread_rounds and len(inventory) == 0:
            # Prefer moving toward nearest needed item in zone (faster path to first delivery)
            if needed_types and self.zone_manager and items:
                bot_zone = self.zone_manager.get_zone_for_bot(bot_id)
                needed_in_zone = [
                    item for item in items
                    if item["type"] in needed_types
                    and ZoneManager.is_in_zone_static(tuple(item["position"]), bot_zone)
                ]
                if needed_in_zone:
                    nearest = min(
                        needed_in_zone,
                        key=lambda it: abs(it["position"][0] - bx) + abs(it["position"][1] - by),
                    )
                    occupied = self.get_occupied_and_blocked(bot_id)
                    move = get_move_towards_adjacent(
                        (bx, by), tuple(nearest["position"]),
                        self.walls, self.shelves, occupied, self.width, self.height,
                    )
                    if move:
                        self.record_move_attempt(bot_id, (bx, by), move)
                        return {"bot": bot_id, "action": move}
            spread_dirs = [(-1, 0, "move_left"), (0, -1, "move_up"), (0, 1, "move_down"), (1, 0, "move_right")]
            # Left/up first for spawn at right side (x=28) to reach zones 0,1 faster
            if self._spawn_pos is not None and (bx, by) == self._spawn_pos:
                spread_dirs = [(-1, 0, "move_left"), (0, -1, "move_up"), (0, 1, "move_down"), (1, 0, "move_right")]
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
        
        # Useless inventory and others have useful: park at map edge to reduce corridor blocking (Nightmare)
        if len(inventory) >= 3 and not useful_now and len(drop_off_zones) >= 3:
            others_with_useful = any(
                get_useful_inventory_items(b["inventory"], needed)
                for b in state["bots"] if b["id"] != bot_id
            )
            if others_with_useful:
                # Parking target: left or right edge (split by bot_id to avoid all going same way)
                edge_x = 0 if (bot_id % 2 == 0) else (self.width - 1)
                # Pick a cell on the edge that isn't wall/shelf/drop-off; prefer same y or center y
                drop_off_set = set(tuple(z) for z in drop_off_zones)
                for py in [by, self.height // 2, 0, self.height - 1]:
                    park_cell = (edge_x, py)
                    if 0 <= py < self.height and park_cell not in self.walls and park_cell not in self.shelves and park_cell not in drop_off_set:
                        move = self._navigate_to(bot_id, (bx, by), park_cell, fallback_ignore=True)
                        if move:
                            return {"bot": bot_id, "action": move}
                        break
        
        # Move towards zone center to spread bots across the map
        # Skip if zone center is a drop-off (avoid collect-bots blocking delivery)
        drop_off_set = set(tuple(z) for z in drop_off_zones)
        if self.zone_manager:
            zone = self.zone_manager.get_zone_for_bot(bot_id)
            cx, cy = (zone[0] + zone[2]) // 2, (zone[1] + zone[3]) // 2
            if (bx, by) != (cx, cy) and (cx, cy) not in drop_off_set:
                move = self._navigate_to(bot_id, (bx, by), (cx, cy), fallback_ignore=True)
                if move:
                    return {"bot": bot_id, "action": move}
        
        # Idle walk: prefer direction with highest openness to avoid blocking corridors
        occupied = self.get_occupied_and_blocked(bot_id)
        dirs = [(0, -1, "move_up"), (-1, 0, "move_left"), (0, 1, "move_down"), (1, 0, "move_right")]
        openness_map = getattr(self, "_cell_openness", {})
        best_mv, best_score = None, -1
        for dx, dy, mv in dirs:
            nx, ny = bx + dx, by + dy
            if 0 <= nx < self.width and 0 <= ny < self.height:
                cell = (nx, ny)
                if cell not in self.walls and cell not in self.shelves and cell not in occupied:
                    openness = openness_map.get(cell, 0)
                    if openness > best_score:
                        best_score, best_mv = openness, mv
        if best_mv:
            self.record_move_attempt(bot_id, (bx, by), best_mv)
            return {"bot": bot_id, "action": best_mv}
        
        return {"bot": bot_id, "action": "wait"}

    def _imitation_hybrid_overrides(self, state: Dict, actions_list: List[Dict]) -> List[Dict]:
        """
        Override imitation actions with heuristic when situation is unambiguous:
        - Bot on drop-off with useful inventory -> drop_off
        - Bot adjacent to needed item and inventory < 3 -> pick_up
        """
        orders = state.get("orders", [])
        active_order = next((o for o in orders if o.get("status") == "active"), None)
        needed = calculate_needed_items(active_order) if active_order else {}
        preview = next((o for o in orders if o.get("status") == "preview"), None)
        if preview:
            for t in preview.get("items_required", []):
                needed[t] = needed.get(t, 0) + 1
        needed_types = set(needed.keys()) if needed else set()
        drop_off_zones = state.get("drop_off_zones") or ([state["drop_off"]] if state.get("drop_off") else [])
        drop_off_set = set(tuple(z) for z in drop_off_zones)
        items = state.get("items", [])
        bots_by_id = {b["id"]: b for b in state["bots"]}

        for ad in actions_list:
            bid = ad.get("bot")
            if bid is None:
                continue
            bot = bots_by_id.get(bid)
            if not bot:
                continue
            pos = tuple(bot["position"])
            inv = bot.get("inventory", [])

            if pos in drop_off_set and get_useful_inventory_items(inv, needed or {}):
                ad["action"] = "drop_off"
                ad.pop("item_id", None)
                continue
            if len(inv) >= 3:
                continue
            for item in items:
                ix, iy = item["position"]
                if abs(pos[0] - ix) + abs(pos[1] - iy) == 1 and item["type"] in needed_types:
                    ad["action"] = "pick_up"
                    ad["item_id"] = item["id"]
                    break
        return actions_list

    def decide_actions(self, state: Dict) -> List[Dict]:
        """
        Decide actions for all bots.
        
        Args:
            state: Full game state
        
        Returns:
            List of action dicts
        """
        if self._imitation_policy and len(state["bots"]) == 20:
            try:
                actions_out = self._imitation_policy.get_actions(state)
                return self._imitation_hybrid_overrides(state, actions_out)
            except Exception:
                pass

        if self._mappo_policy and len(state["bots"]) == 20:
            try:
                return self._mappo_policy.get_actions(state)
            except Exception:
                pass

        # Reset coordinator for this round
        self.coordinator.reset_assignments()
        
        # Update game state
        self.game_state = state
        
        # Discover hidden obstacles from failed moves (permanent additions to self.shelves)
        if state["round"] > 0:
            self.discover_hidden_obstacles(state)
        
        # Cells that failed last round - treat as blocked for pathfinding
        self._blocked_this_round = self.get_blocked_cells_from_failed_moves(state) if state["round"] > 0 else set()
        
        # Track stuck bots (haven't moved in N rounds, or oscillating between 2–3 cells)
        # Nightmare (3 drop-off zones): use 2 rounds for faster backup when one bot has last item
        # Order-completing bots: use threshold 1 for faster stuck escape when they have last item
        self._stuck_bot_ids = set()
        drop_off_zones_count = len(state.get("drop_off_zones", [state.get("drop_off")] if state.get("drop_off") else []))
        stuck_threshold = 2 if drop_off_zones_count >= 3 else 3
        active_order = next((o for o in state["orders"] if o.get("status") == "active" and not o["complete"]), None)
        needed_global = calculate_needed_items(active_order) if active_order else {}
        for bot in state["bots"]:
            bid = bot["id"]
            pos = tuple(bot["position"])
            if self._bot_position_history.get(bid) == pos:
                self._bot_stuck_rounds[bid] = self._bot_stuck_rounds.get(bid, 0) + 1
            else:
                self._bot_stuck_rounds[bid] = 0
            self._bot_position_history[bid] = pos
            has_order_completing = needed_global and would_complete_order(bot, needed_global)
            effective_threshold = 1 if (drop_off_zones_count >= 3 and has_order_completing) else stuck_threshold
            if self._bot_stuck_rounds.get(bid, 0) >= effective_threshold:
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
        
        # active_order and needed_global already computed above for stuck detection
        # NOTE: Do NOT adjust needed_global for in-transit here — it's used for delivery bot
        # selection and must reflect raw order needs. Per-bot in-transit adjustment happens
        # inside find_best_item_in_zone() to prevent over-collection.
        
        # Delivery token: assign bots per drop-off zone (2 per zone for Nightmare; more when backlog is high)
        drop_off_zones_cur = state.get("drop_off_zones", [state["drop_off"]])
        delivering = [b for b in state["bots"] if get_useful_inventory_items(b["inventory"], needed_global)]
        
        self._bot_priorities = self._compute_bot_priorities(
            state, needed_global, active_order, drop_off_zones_cur
        )
        
        self._delivery_bot_ids = {}
        assigned_bots = set()
        num_delivering = len(delivering)
        if len(drop_off_zones_cur) >= 3 and num_delivering > 6:
            max_per_zone = min(4, (num_delivering + 2) // 3)
        else:
            max_per_zone = 2 if len(drop_off_zones_cur) >= 3 else 1
        
        # When 3 zones and 1-3 delivering: assign round-robin so all 3 drop-off cells get used
        if len(drop_off_zones_cur) == 3 and 1 <= num_delivering <= 3:
            for i, bot in enumerate(delivering):
                zone_idx = i % 3
                if zone_idx not in self._delivery_bot_ids:
                    self._delivery_bot_ids[zone_idx] = []
                self._delivery_bot_ids[zone_idx].append(bot["id"])
                assigned_bots.add(bot["id"])
        else:
            for zone_idx, zone_pos in enumerate(drop_off_zones_cur):
                zone_tuple = tuple(zone_pos)
                zone_bots = []
                for _ in range(max_per_zone):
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
                        zone_bots.append(best_bot["id"])
                        assigned_bots.add(best_bot["id"])
                if zone_bots:
                    self._delivery_bot_ids[zone_idx] = zone_bots
        
        # Sort bots: order-completing first, then all delivery bots (useful inventory + should_deliver), then others
        delivery_bot_set = set()
        for b in state["bots"]:
            if get_useful_inventory_items(b["inventory"], needed_global) and active_order and should_deliver(b, active_order, drop_off_zones_cur):
                delivery_bot_set.add(b["id"])
        for bids in self._delivery_bot_ids.values():
            if isinstance(bids, list):
                delivery_bot_set.update(bids)
            else:
                delivery_bot_set.add(bids)
        def _zone_for_bot(bid):
            for idx, bids in self._delivery_bot_ids.items():
                if isinstance(bids, list):
                    if bid in bids:
                        return idx
                elif bids == bid:
                    return idx
            return 999
        bots_sorted = sorted(
            state["bots"],
            key=lambda b: (
                self._bot_priorities.get(b["id"], 4),
                _zone_for_bot(b["id"]),
            ),
        )

        # Global task assignment (optional): assign items to bots to minimize total travel
        self._global_item_assignments = {}
        if USE_GLOBAL_ASSIGNMENT and active_order and needed_global:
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
            # Collision prediction: record this bot's next position for later bots in this round
            bot_pos = tuple(bot["position"])
            act = action.get("action", "wait")
            if act.startswith("move_"):
                dest = self.get_destination_cell(bot_pos, act)
                if dest is not None:
                    self._planned_bot_positions[bot["id"]] = dest
            else:
                self._planned_bot_positions[bot["id"]] = bot_pos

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
                                # Count delivery bots (up to 6 for Nightmare: 2 per zone)
                                delivery_bot_ids_flat = set()
                                for v in self._delivery_bot_ids.values():
                                    if isinstance(v, list):
                                        delivery_bot_ids_flat.update(v)
                                    else:
                                        delivery_bot_ids_flat.add(v)
                                delivery_count = len(delivery_bot_ids_flat)
                                
                                # Count bots with full inventory not delivering (stuck bots)
                                stuck_bots = [b for b in data["bots"] 
                                              if len(b["inventory"]) >= 3 
                                              and b["id"] not in delivery_bot_ids_flat]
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
                                
                                print(f"  [NIGHTMARE] Delivering: {delivery_count}/6 | Stuck: {stuck_count}/20{order_info}")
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
    parser = argparse.ArgumentParser(description="Grocery Bot - NM i AI 2026")
    parser.add_argument("ws_url", help="WebSocket URL (e.g. wss://game.ainm.no/ws?token=...)")
    parser.add_argument("--mappo", type=str, help="Path to MAPPO model for Nightmare (20 bots)")
    parser.add_argument("--imitation", type=str, help="Path to imitation model for Nightmare (20 bots)")
    args = parser.parse_args()

    ws_url = args.ws_url
    if not ws_url.startswith("wss://"):
        print("Error: WebSocket URL must start with wss://")
        sys.exit(1)

    base_dir = os.path.dirname(os.path.abspath(__file__))

    mappo_path = None
    if args.mappo:
        mappo_path = args.mappo
        if not os.path.isabs(mappo_path):
            mappo_path = os.path.join(base_dir, mappo_path)

    imitation_path = None
    if args.imitation:
        imitation_path = args.imitation
        if not os.path.isabs(imitation_path):
            imitation_path = os.path.join(base_dir, imitation_path)

    bot = GroceryBot(
        ws_url,
        mappo_model_path=mappo_path,
        imitation_model_path=imitation_path,
    )
    
    try:
        asyncio.run(bot.play())
    except KeyboardInterrupt:
        print("\nShutting down...")


if __name__ == "__main__":
    main()
