"""Strategy and coordination for multiple bots."""

from typing import Dict, List, Tuple, Set, Optional


class ZoneManager:
    """Manages zone assignment for multi-bot coordination."""
    
    def __init__(self, width: int, height: int, num_bots: int):
        self.width = width
        self.height = height
        self.num_bots = num_bots
        self.zones = self._create_zones()
    
    def _create_zones(self) -> List[Tuple[int, int, int, int]]:
        """
        Create zones by dividing the map vertically (for parallel aisles).
        Returns list of (x_start, y_start, x_end, y_end) tuples.
        """
        if self.num_bots == 1:
            # Single bot gets entire map
            return [(0, 0, self.width, self.height)]
        
        # Cap number of zones to ensure each zone is at least 4 cells wide
        # This prevents zones becoming too narrow (1-2 cells) with many bots
        max_zones = max(1, self.width // 4)
        num_zones = min(self.num_bots, max_zones)
        
        # Divide map vertically into zones
        zone_width = self.width // num_zones
        zones = []
        
        for i in range(num_zones):
            x_start = i * zone_width
            # Last zone gets any remaining width
            x_end = (i + 1) * zone_width if i < num_zones - 1 else self.width
            zones.append((x_start, 0, x_end, self.height))
        
        return zones
    
    def get_zone_for_bot(self, bot_id: int) -> Tuple[int, int, int, int]:
        """Get the assigned zone for a specific bot."""
        return self.zones[bot_id % len(self.zones)]
    
    def is_in_zone(self, pos: Tuple[int, int], zone: Tuple[int, int, int, int]) -> bool:
        """Check if a position is within a zone."""
        x, y = pos
        x_start, y_start, x_end, y_end = zone
        return x_start <= x < x_end and y_start <= y < y_end
    
    @staticmethod
    def is_in_zone_static(pos: Tuple[int, int], zone: Tuple[int, int, int, int]) -> bool:
        """Static method to check if a position is within a zone."""
        x, y = pos
        x_start, y_start, x_end, y_end = zone
        return x_start <= x < x_end and y_start <= y < y_end


class BotCoordinator:
    """Coordinates multiple bots to avoid conflicts and optimize item collection."""
    
    def __init__(self):
        # Track which bot is assigned to which item
        self.bot_assignments: Dict[int, Optional[str]] = {}
        # Track which items are being targeted
        self.targeted_items: Set[str] = set()
    
    def reset_assignments(self):
        """Clear all assignments for a new round."""
        self.bot_assignments.clear()
        self.targeted_items.clear()
    
    def assign_item(self, bot_id: int, item_id: str):
        """Assign an item to a bot."""
        self.bot_assignments[bot_id] = item_id
        self.targeted_items.add(item_id)

    def add_targeted(self, item_id: str):
        """Mark item as targeted (e.g. from global assignment) without assigning to a bot."""
        self.targeted_items.add(item_id)

    def is_item_targeted(self, item_id: str) -> bool:
        """Check if an item is already being targeted by another bot."""
        return item_id in self.targeted_items
    
    def get_assignment(self, bot_id: int) -> Optional[str]:
        """Get the current assignment for a bot."""
        return self.bot_assignments.get(bot_id)


def calculate_needed_items(active_order: Dict) -> Dict[str, int]:
    """
    Calculate which items are still needed for the active order.
    
    Args:
        active_order: The active order dict with items_required and items_delivered
    
    Returns:
        Dict mapping item types to quantities still needed
    """
    needed = {}
    
    # Count required items
    for item in active_order["items_required"]:
        needed[item] = needed.get(item, 0) + 1
    
    # Subtract already delivered items
    for item in active_order["items_delivered"]:
        needed[item] = needed.get(item, 0) - 1
    
    # Remove items that are fully delivered
    needed = {k: v for k, v in needed.items() if v > 0}
    
    return needed


def calculate_in_transit_items(bots: List[Dict], needed_items: Dict[str, int]) -> Dict[str, int]:
    """
    Calculate which needed items are already in bots' inventories (in transit).
    
    Args:
        bots: List of all bots with their inventories
        needed_items: Dict of item types still needed for active order
    
    Returns:
        Dict mapping item types to quantities already in transit
    """
    in_transit = {}
    
    for bot in bots:
        for item_type in bot["inventory"]:
            if item_type in needed_items:
                in_transit[item_type] = in_transit.get(item_type, 0) + 1
    
    return in_transit


def calculate_remaining_needed_items(
    active_order: Dict,
    bots: List[Dict]
) -> Dict[str, int]:
    """
    Calculate which items are still needed accounting for in-transit items.
    
    Args:
        active_order: The active order dict
        bots: List of all bots
    
    Returns:
        Dict mapping item types to quantities still needed (after subtracting in-transit)
    """
    needed = calculate_needed_items(active_order)
    in_transit = calculate_in_transit_items(bots, needed)
    
    # Subtract in-transit from needed
    remaining = {}
    for item_type, count in needed.items():
        remaining_count = count - in_transit.get(item_type, 0)
        if remaining_count > 0:
            remaining[item_type] = remaining_count
    
    return remaining


def get_useful_inventory_items(inventory: List[str], needed_items: Dict[str, int]) -> List[str]:
    """
    Get items from inventory that match the active order needs.
    
    Args:
        inventory: List of item types in bot's inventory
        needed_items: Dict of item types still needed
    
    Returns:
        List of useful items in inventory
    """
    useful = []
    needed_copy = needed_items.copy()
    
    for item in inventory:
        if needed_copy.get(item, 0) > 0:
            useful.append(item)
            needed_copy[item] -= 1
    
    return useful


def find_nearest_item(
    bot_pos: Tuple[int, int],
    items: List[Dict],
    needed_types: Set[str],
    coordinator: BotCoordinator,
    bot_id: int,
) -> Optional[Dict]:
    """
    Find the nearest needed item that isn't already targeted by another bot.
    
    Args:
        bot_pos: Bot's current position (x, y)
        items: List of all items on the map
        needed_types: Set of item types that are needed
        coordinator: BotCoordinator instance
        bot_id: Current bot's ID
    
    Returns:
        The nearest untargeted item, or None
    """
    best_item = None
    best_distance = float('inf')
    
    for item in items:
        # Skip if wrong type
        if item["type"] not in needed_types:
            continue
        
        # Skip if already targeted by another bot
        if coordinator.is_item_targeted(item["id"]) and coordinator.get_assignment(bot_id) != item["id"]:
            continue
        
        # Calculate Manhattan distance
        ix, iy = item["position"]
        bx, by = bot_pos
        distance = abs(bx - ix) + abs(by - iy)
        
        if distance < best_distance:
            best_distance = distance
            best_item = item
    
    return best_item


def should_deliver(
    bot: Dict,
    active_order: Dict,
    drop_off_zones: List[List[int]],
) -> bool:
    """
    Determine if a bot should deliver items now.
    
    Args:
        bot: Bot dict with position and inventory
        active_order: Active order dict
        drop_off_zones: List of drop-off zone positions
    
    Returns:
        True if bot should deliver
    """
    inventory = bot["inventory"]
    
    # No items to deliver
    if not inventory:
        return False
    
    # Calculate what's still needed
    needed = calculate_needed_items(active_order)
    
    # Check if we have useful items
    useful = get_useful_inventory_items(inventory, needed)
    
    # Deliver if:
    # 1. Inventory is full and we have useful items
    # 2. We're at a drop-off zone and have useful items
    # 3. Inventory covers all remaining needs for the order (prioritize +5 bonus)
    bx, by = bot["position"]
    at_dropoff = any(bx == dz[0] and by == dz[1] for dz in drop_off_zones)
    
    if useful:
        # Check if inventory satisfies all remaining needs
        remaining_after_inv = {k: v for k, v in needed.items() 
                                if needed.get(k, 0) > inventory.count(k)}
        
        # Multi-zone mode (Nightmare): deliver with any useful items
        # 3 zones + 20 bots means low congestion; fast order completion > per-trip efficiency
        if len(drop_off_zones) >= 3:
            return True
        
        # Standard mode: deliver when inventory is full, at drop-off, or completing order
        if len(inventory) >= 3:
            return True
        if at_dropoff:
            return True
        if not remaining_after_inv:
            return True  # We have everything the order needs — deliver now
    
    return False


def would_complete_order(bot: Dict, needed: Dict[str, int]) -> bool:
    """
    True if this bot's delivery would satisfy all remaining needs for the active order.
    Used to prioritize bots that can complete the order.
    """
    if not needed:
        return False
    inv = bot.get("inventory", [])
    if not inv:
        return False
    remaining = {}
    for k, need_count in needed.items():
        delivered = min(need_count, inv.count(k))
        if need_count - delivered > 0:
            remaining[k] = need_count - delivered
    return len(remaining) == 0


def score_item(
    item: Dict,
    bot_pos: Tuple[int, int],
    needed_items: Dict[str, int],
    preview_items: Set[str],
    drop_off_pos: Tuple[int, int],
    bot_inventory: Optional[List[str]] = None,
    item_type_counts: Optional[Dict[str, int]] = None,
    scarcity_threshold: int = 3,
    shelf_to_dropoff_dist: Optional[Dict[Tuple[int, int], int]] = None,
) -> float:
    """
    Score an item based on multiple factors for smart prioritization.
    
    Args:
        item: Item dict with type and position
        bot_pos: Bot's current position
        needed_items: Dict mapping item types to quantities needed for active order
        preview_items: Set of item types in preview order
        drop_off_pos: Drop-off zone position
        bot_inventory: Bot's current inventory (for order completion bonus)
    
    Returns:
        Score (higher is better)
    """
    ix, iy = item["position"]
    item_type = item["type"]
    bot_inventory = bot_inventory or []
    
    # Distance to item
    distance_to_item = abs(bot_pos[0] - ix) + abs(bot_pos[1] - iy)
    
    # Distance from item to dropoff: use precomputed path length when available
    item_pos_t = (ix, iy)
    if shelf_to_dropoff_dist is not None and item_pos_t in shelf_to_dropoff_dist:
        distance_to_dropoff = shelf_to_dropoff_dist[item_pos_t]
    else:
        distance_to_dropoff = abs(ix - drop_off_pos[0]) + abs(iy - drop_off_pos[1])
    
    # Priority score
    score = 0.0
    
    # Active order items = highest priority
    if item_type in needed_items:
        score += 1000 / (distance_to_item + 1)
        # Bonus if multiple needed
        score += needed_items[item_type] * 100

        # When only 1-2 types left for order, prioritize fetching them to complete faster
        if len(needed_items) <= 2:
            score += 400
        # When exactly one type left for order, extra priority so we complete faster
        if len(needed_items) == 1:
            score += 600

        # ORDER COMPLETION BONUS: Prioritize items that complete the order
        # Check if picking this item would satisfy all remaining needs (using quantities)
        remaining_needs = {}
        for need_type, need_count in needed_items.items():
            have_count = bot_inventory.count(need_type)
            if need_type == item_type:
                have_count += 1  # After picking this item
            remaining = need_count - have_count
            if remaining > 0:
                remaining_needs[need_type] = remaining
        
        if len(remaining_needs) == 0:
            score += 7000  # This completes ALL requirements (quantities)
        elif len(remaining_needs) == 1:
            score += 3000  # Only one type left after this
        
        # Bonus for picking last needed instance of this specific type
        have_this_type = bot_inventory.count(item_type)
        if have_this_type + 1 == needed_items[item_type]:
            score += 500  # Last needed instance of this type

        # Scarcity: few instances of this type on map (Nightmare: use higher threshold 5)
        if item_type_counts is not None:
            count_on_map = item_type_counts.get(item_type, 99)
            if count_on_map <= scarcity_threshold:
                score += 1000
                # When only 1 type left for order, extra priority for scarce items
                if len(needed_items) == 1:
                    score += 1500
    
    # Preview order items = medium priority
    elif item_type in preview_items:
        score += 100 / (distance_to_item + 1)
    
    # Penalize items far from dropoff (longer delivery time)
    score -= distance_to_dropoff * 0.5
    # Round-trip: prefer shorter total route (bot -> shelf -> drop-off)
    round_trip = distance_to_item + distance_to_dropoff
    score -= round_trip * 2

    return score


def find_best_item_in_zone(
    bot_pos: Tuple[int, int],
    items: List[Dict],
    needed_items: Dict[str, int],
    preview_items: Set[str],
    zone: Optional[Tuple[int, int, int, int]],
    drop_off_pos: Tuple[int, int],
    coordinator: BotCoordinator,
    bot_id: int,
    bot_inventory: Optional[List[str]] = None,
    all_bots: Optional[List[Dict]] = None,
    stuck_bot_ids: Optional[Set[int]] = None,
    num_drop_off_zones: int = 1,
    shelf_to_dropoff_dist: Optional[Dict[Tuple[int, int], int]] = None,
) -> Optional[Dict]:
    """
    Find the best item to collect within a bot's zone using smart scoring.
    
    Args:
        bot_pos: Bot's current position
        items: List of all items on the map
        needed_items: Dict of item types and quantities needed for active order
        preview_items: Set of item types in preview order
        zone: Bot's assigned zone (x_start, y_start, x_end, y_end) or None for no zones
        drop_off_pos: Drop-off zone position
        coordinator: BotCoordinator instance
        bot_id: Current bot's ID
        bot_inventory: Bot's current inventory
        all_bots: All bots (for in-transit calculation)
    
    Returns:
        Best item to collect, or None
    """
    bot_inventory = bot_inventory or []

    # Count items per type for scarcity bonus
    item_type_counts: Dict[str, int] = {}
    for it in items:
        t = it["type"]
        item_type_counts[t] = item_type_counts.get(t, 0) + 1

    # Calculate remaining needed items accounting for what other bots have
    if all_bots and needed_items:
        in_transit = {}
        for bot in all_bots:
            if bot["id"] == bot_id:
                continue
            if stuck_bot_ids and bot["id"] in stuck_bot_ids:
                continue
            for item_type in bot["inventory"]:
                if item_type in needed_items:
                    in_transit[item_type] = in_transit.get(item_type, 0) + 1
        
        adjusted_needed = {}
        for item_type, count in needed_items.items():
            in_transit_count = in_transit.get(item_type, 0)
            # When 1 type left: always allow backup bot (effective -1) so we don't wait on stuck bot
            # When 2 types left: same (backup for stuck)
            if len(needed_items) == 1:
                effective_in_transit = max(0, in_transit_count - 1)
            elif len(needed_items) <= 2:
                effective_in_transit = max(0, in_transit_count - 1)
            else:
                effective_in_transit = in_transit_count
            remaining = count - effective_in_transit
            if remaining > 0:
                adjusted_needed[item_type] = remaining
        needed_items = adjusted_needed
    
    # Filter items in bot's zone (if zones are enabled)
    if zone:
        zone_items = [
            item for item in items 
            if ZoneManager.is_in_zone_static(tuple(item["position"]), zone)
        ]
        
        # If no items in zone, look outside (emergency fallback)
        if not zone_items:
            zone_items = items
    else:
        zone_items = items
    
    best_item = None
    best_score = -float('inf')
    
    for item in zone_items:
        item_type = item["type"]
        # Skip if already targeted (unless 1 type left: always allow backup; or 2 types + scarce)
        if coordinator.is_item_targeted(item["id"]) and coordinator.get_assignment(bot_id) != item["id"]:
            count_on_map = item_type_counts.get(item_type, 99)
            if len(needed_items) == 1:
                pass  # always allow backup when 1 type left
            elif len(needed_items) <= 2 and count_on_map <= 2:
                pass  # allow backup when scarce
            else:
                continue

        # Skip if not needed at all
        if item_type not in needed_items and item_type not in preview_items:
            continue
        
        # Skip if we already have enough of this type (avoid duplicates)
        if item_type in needed_items:
            have_count = bot_inventory.count(item_type)
            need_count = needed_items[item_type]
            if have_count >= need_count:
                continue
        
        # Calculate score with inventory for order completion bonus
        item_score = score_item(
            item, bot_pos, needed_items, preview_items, drop_off_pos,
            bot_inventory, item_type_counts=item_type_counts,
            scarcity_threshold=5 if num_drop_off_zones >= 3 else 3,
            shelf_to_dropoff_dist=shelf_to_dropoff_dist,
        )
        
        if item_score > best_score:
            best_score = item_score
            best_item = item
    
    return best_item


def assign_items_globally(
    bots: List[Dict],
    items: List[Dict],
    needed_items: Dict[str, int],
    drop_off_zones: List[List[int]],
    active_order: Optional[Dict],
    stuck_bot_ids: Optional[Set[int]] = None,
) -> Dict[int, List[Dict]]:
    """
    Assign needed items to bots to minimize total travel distance (greedy).
    Returns Dict[bot_id, [item1, item2, ...]] - ordered list of items to collect.
    """
    stuck_bot_ids = stuck_bot_ids or set()
    result: Dict[int, List[Dict]] = {}

    # Collecting bots: not delivering, not stuck, have room
    collecting = [
        b for b in bots
        if b["id"] not in stuck_bot_ids
        and len(b["inventory"]) < 3
        and not (active_order and should_deliver(b, active_order, drop_off_zones))
    ]
    if not collecting or not needed_items:
        return result

    # Adjust needed for in-transit (exclude stuck bots - they may not deliver)
    in_transit: Dict[str, int] = {}
    for bot in bots:
        if bot["id"] in stuck_bot_ids:
            continue
        for t in bot.get("inventory", []):
            if t in needed_items:
                in_transit[t] = in_transit.get(t, 0) + 1
    adjusted = {}
    for t, count in needed_items.items():
        rem = count - in_transit.get(t, 0)
        if rem > 0:
            adjusted[t] = rem
    needed_items = adjusted
    if not needed_items:
        return result

    # Build list of items to assign (by type, up to needed count per type)
    type_counts: Dict[str, int] = {}
    items_to_assign: List[Dict] = []
    for item in items:
        t = item["type"]
        if t not in needed_items:
            continue
        have = type_counts.get(t, 0)
        if have < needed_items[t]:
            items_to_assign.append(item)
            type_counts[t] = have + 1

    if not items_to_assign:
        return result

    # Assign drop-off per bot. Del 5: Nightmare (3 zones) – spread collectors by bot_id % 3.
    def dropoff_for_bot(bot_id: int, bot_pos: Tuple[int, int]) -> Tuple[int, int]:
        if len(drop_off_zones) >= 3:
            zone_idx = bot_id % len(drop_off_zones)
            return tuple(drop_off_zones[zone_idx])
        best = tuple(drop_off_zones[0])
        best_d = float("inf")
        for dz in drop_off_zones:
            d = abs(bot_pos[0] - dz[0]) + abs(bot_pos[1] - dz[1])
            if d < best_d:
                best_d = d
                best = tuple(dz)
        return best

    assigned_items: Set[str] = set()
    bot_load: Dict[int, int] = {b["id"]: 0 for b in collecting}

    # Greedy: (cost, bot_id, item) sorted by cost ascending
    # Nightmare: order prioritization – give completion bonus so bots that complete orders get priority
    need_for_order = calculate_needed_items(active_order) if active_order else {}
    is_nightmare = len(drop_off_zones) >= 3
    COMPLETION_BONUS = 800  # cost reduction when this assignment would complete the order
    COMPLETION_BONUS_NEAR_END = 400  # extra when 1-2 types left (prioritize finishing order)

    candidates: List[Tuple[float, int, Dict]] = []
    for bot in collecting:
        bid = bot["id"]
        bpos = tuple(bot["position"])
        dropoff = dropoff_for_bot(bid, bpos)
        for item in items_to_assign:
            if item["id"] in assigned_items:
                continue
            if item["type"] not in needed_items:
                continue
            ix, iy = item["position"]
            dist_bot_item = abs(bpos[0] - ix) + abs(bpos[1] - iy)
            dist_item_drop = abs(ix - dropoff[0]) + abs(iy - dropoff[1])
            cost = dist_bot_item + dist_item_drop
            # Order prioritization: if this bot picking this item completes the order, prioritize
            if is_nightmare and need_for_order:
                bot_with_item = {**bot, "inventory": bot["inventory"] + [item["type"]]}
                if would_complete_order(bot_with_item, need_for_order):
                    cost -= COMPLETION_BONUS
                    if len(need_for_order) <= 2:
                        cost -= COMPLETION_BONUS_NEAR_END
            candidates.append((cost, bid, item))

    candidates.sort(key=lambda x: x[0])

    for cost, bid, item in candidates:
        if item["id"] in assigned_items:
            continue
        if bot_load[bid] >= 3:
            continue
        assigned_items.add(item["id"])
        bot_load[bid] += 1
        if bid not in result:
            result[bid] = []
        result[bid].append(item)

    # Sort each bot's list by nearest-first (greedy route order)
    for bid in result:
        b = next(x for x in collecting if x["id"] == bid)
        bpos = tuple(b["position"])
        dropoff = dropoff_for_bot(bid, bpos)
        route = result[bid]
        # Greedy nearest-neighbor order
        ordered = []
        pos = bpos
        remaining = list(route)
        while remaining:
            best = min(remaining, key=lambda it: abs(pos[0] - it["position"][0]) + abs(pos[1] - it["position"][1]))
            ordered.append(best)
            remaining.remove(best)
            pos = tuple(best["position"])
        result[bid] = ordered

    return result


def find_best_multi_item_route(
    bot_pos: Tuple[int, int],
    items: List[Dict],
    needed_items: Dict[str, int],
    zone: Optional[Tuple[int, int, int, int]],
    drop_off_pos: Tuple[int, int],
    coordinator: BotCoordinator,
    bot_id: int,
    bot_inventory: Optional[List[str]] = None,
    all_bots: Optional[List[Dict]] = None,
    stuck_bot_ids: Optional[Set[int]] = None,
    max_items: int = 3,
) -> List[Dict]:
    """
    Find a route of 2-3 items to collect before delivering (greedy nearest-neighbor).
    Returns list of item dicts in order: [item1, item2, item3].
    """
    bot_inventory = bot_inventory or []
    slots_left = 3 - len(bot_inventory)
    if slots_left < 2:
        return []

    # Adjusted needed (same logic as find_best_item_in_zone)
    if all_bots and needed_items:
        in_transit = {}
        for bot in all_bots:
            if bot["id"] == bot_id:
                continue
            if stuck_bot_ids and bot["id"] in stuck_bot_ids:
                continue
            for item_type in bot["inventory"]:
                if item_type in needed_items:
                    in_transit[item_type] = in_transit.get(item_type, 0) + 1
        adjusted_needed = {}
        for item_type, count in needed_items.items():
            in_transit_count = in_transit.get(item_type, 0)
            if len(needed_items) == 1:
                effective_in_transit = max(0, in_transit_count - 1)
            else:
                effective_in_transit = in_transit_count
            remaining = count - effective_in_transit
            if remaining > 0:
                adjusted_needed[item_type] = remaining
        needed_items = adjusted_needed

    if not needed_items:
        return []

    # Filter items in zone
    if zone:
        candidates = [i for i in items if ZoneManager.is_in_zone_static(tuple(i["position"]), zone)]
        if not candidates:
            candidates = items
    else:
        candidates = items

    route = []
    current_pos = bot_pos
    used_item_ids: Set[str] = set()

    for _ in range(min(slots_left, max_items)):
        best_item = None
        best_dist = float("inf")
        for item in candidates:
            if item["id"] in used_item_ids:
                continue
            if coordinator.is_item_targeted(item["id"]) and coordinator.get_assignment(bot_id) != item["id"]:
                continue
            itype = item["type"]
            if itype not in needed_items:
                continue
            have = bot_inventory.count(itype) + sum(1 for r in route if r["type"] == itype)
            if have >= needed_items[itype]:
                continue
            ix, iy = item["position"]
            dist = abs(current_pos[0] - ix) + abs(current_pos[1] - iy)
            if dist < best_dist:
                best_dist = dist
                best_item = item
        if best_item is None:
            break
        route.append(best_item)
        used_item_ids.add(best_item["id"])
        current_pos = tuple(best_item["position"])

    return route


def get_preview_items(orders: List[Dict]) -> Set[str]:
    """
    Get item types from the preview order (if available).
    
    Args:
        orders: List of orders with status field
    
    Returns:
        Set of item types in the preview order
    """
    preview_order = next((o for o in orders if o.get("status") == "preview"), None)
    
    if not preview_order:
        return set()
    
    return set(preview_order["items_required"])


def assign_bot_roles(
    bots: List[Dict],
    items: List[Dict],
    orders: List[Dict],
    coordinator: BotCoordinator,
) -> Dict[int, str]:
    """
    Assign roles to bots based on their positions and game state.
    Simple strategy: all bots work on the active order, but avoid targeting the same items.
    
    Args:
        bots: List of bot dicts
        items: List of item dicts
        orders: List of order dicts
        coordinator: BotCoordinator instance
    
    Returns:
        Dict mapping bot_id to role ("deliver", "collect_active", "collect_preview", "wait")
    """
    roles = {}
    
    # Get active order
    active_order = next((o for o in orders if o.get("status") == "active"), None)
    if not active_order:
        return {bot["id"]: "wait" for bot in bots}
    
    # Calculate needed items
    needed = calculate_needed_items(active_order)
    needed_types = set(needed.keys())
    
    for bot in bots:
        bot_id = bot["id"]
        inventory = bot["inventory"]
        
        # If bot has useful items and inventory is full or near dropoff, deliver
        useful = get_useful_inventory_items(inventory, needed)
        if useful and (len(inventory) >= 3 or len(useful) > 0):
            roles[bot_id] = "deliver"
            continue
        
        # If active order still needs items, collect them
        if needed_types:
            roles[bot_id] = "collect_active"
        else:
            # Active order is complete (items in transit), prepare for next order
            preview_types = get_preview_items(orders)
            if preview_types and len(inventory) < 3:
                roles[bot_id] = "collect_preview"
            else:
                roles[bot_id] = "wait"
    
    return roles
