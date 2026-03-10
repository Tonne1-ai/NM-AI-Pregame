# Strategy Guide

## Current Implementation

The bot uses a greedy strategy with basic coordination:

### Phase 1: Decide Role
Each bot is assigned one of these roles each round:
- **deliver**: Has useful items and should deliver them
- **collect_active**: Should collect items for the active order
- **collect_preview**: Active order is nearly done, pre-collect for next order
- **wait**: Nothing to do

### Phase 2: Execute Action
Based on role:

1. **Deliver Phase**:
   - If at drop-off zone → drop off
   - Otherwise → navigate to drop-off zone

2. **Collect Phase**:
   - Find nearest needed item not targeted by other bots
   - If adjacent to item → pick up
   - Otherwise → navigate towards item

3. **Coordination**:
   - `BotCoordinator` tracks which bot targets which item
   - Prevents multiple bots from going after the same item

## How It Works

### Pathfinding
- Uses BFS (Breadth-First Search) to find shortest path
- Avoids walls, shelves, and other bots
- Returns only the **next move**, not full path (adapts to dynamic obstacles)

### Item Selection
- Calculates what items are still needed for active order
- Finds nearest item of needed type
- Skips items already targeted by other bots

### Delivery Logic
Delivers when:
- Inventory is full (3 items) AND has useful items
- Or already at drop-off AND has useful items

## Improvements You Could Make

### 1. Zone Assignment (for multiple bots)
Instead of all bots competing for the same items, divide the map into zones:

```python
def assign_zone(bot_id, num_bots, width):
    zone_width = width // num_bots
    zone_x = bot_id * zone_width
    return (zone_x, zone_x + zone_width)

# Each bot only targets items in their zone
```

### 2. A* Pathfinding
Replace BFS with A* for faster pathfinding:

```python
def a_star(start, goal, walls, shelves, width, height):
    # Use Manhattan distance as heuristic
    def heuristic(pos):
        return abs(pos[0] - goal[0]) + abs(pos[1] - goal[1])
    
    # Priority queue with f = g + h
    # ...
```

### 3. Order Prioritization
Focus on nearly-complete orders first:

```python
def prioritize_orders(orders):
    # Sort by completion percentage
    active = orders[0]
    delivered = len(active["items_delivered"])
    required = len(active["items_required"])
    completion = delivered / required
    
    # If >75% complete, push hard to finish it
    if completion > 0.75:
        return "rush_mode"
```

### 4. Inventory Optimization
Be smarter about what to pick up:

```python
# Don't pick up duplicate items if order only needs 1
# Prioritize items that appear in both active and preview orders
# Drop off partial deliveries if it opens space for better items
```

### 5. Collision Prediction
Predict where other bots will be next round:

```python
def predict_positions(bots, actions):
    next_positions = {}
    for bot, action in zip(bots, actions):
        next_pos = simulate_move(bot["position"], action)
        next_positions[bot["id"]] = next_pos
    return next_positions

# Use predictions to avoid head-on collisions
```

### 6. Multi-Stop Routes
Instead of one item at a time, plan routes that pick up multiple items:

```python
# Calculate optimal route to collect 3 items, then deliver
route = tsp_solve(bot_pos, needed_items[:3], drop_off)
```

### 7. Dynamic Role Switching
Allow bots to take over abandoned tasks:

```python
# If bot A is stuck (hasn't moved in 3 rounds)
# Release its assigned item for bot B to take over
```

## Difficulty-Specific Strategies

### Easy (1 bot)
- Simple greedy works well
- Focus on pathfinding efficiency

### Medium (3 bots)
- Basic coordination prevents conflicts
- Consider zone assignment

### Hard (5 bots)
- Zone assignment becomes important
- Need better collision avoidance

### Expert (10 bots)
- Critical: zone assignment + role specialization
- Some bots should focus on delivery, others on collection
- Need sophisticated coordination

### Nightmare (20 bots, 3 drop-off zones)
- Advanced: use multiple drop-off zones strategically
- Designate bots to specific zones + specific drop-off points
- May need centralized task queue system

## Testing Strategy Changes

1. Test on Easy first to verify basic logic
2. Compare scores before/after changes
3. Watch for regressions (strategy breaks on edge cases)
4. Test across all difficulty levels
5. Daily rotation means test same day for fair comparison

## Scoring Targets

Rough estimates (depends on strategy quality):

| Difficulty | Items/Game | Orders/Game | Estimated Score |
|------------|------------|-------------|-----------------|
| Easy       | 15-25      | 3-6         | 30-55           |
| Medium     | 30-50      | 6-12        | 60-110          |
| Hard       | 50-80      | 10-18       | 100-170         |
| Expert     | 80-120     | 16-28       | 160-260         |
| Nightmare  | 100-180    | 20-40       | 200-380         |

**Leaderboard score = sum of best across all 5 maps**

Good luck! 🎯
