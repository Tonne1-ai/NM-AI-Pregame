# Architecture Overview

## System Architecture

```
┌─────────────────────────────────────────────────────────────┐
│                    NM i AI Grocery Bot                       │
│                                                              │
│  ┌────────────┐      ┌──────────────┐      ┌─────────────┐ │
│  │   bot.py   │ ───> │ strategy.py  │ ───> │pathfinding │ │
│  │            │      │              │      │    .py     │ │
│  │ WebSocket  │      │ Coordinator  │      │            │ │
│  │  Client    │      │ Multi-agent  │      │ BFS Path   │ │
│  │            │      │  Planning    │      │  Finding   │ │
│  └────────────┘      └──────────────┘      └─────────────┘ │
│       │                                                      │
│       │ WebSocket (wss://)                                  │
│       │                                                      │
└───────┼──────────────────────────────────────────────────────┘
        │
        ▼
┌─────────────────────────────────────────────────────────────┐
│              Game Server (game-dev.ainm.no)                  │
│                                                              │
│  • Validates actions                                         │
│  • Updates game state                                        │
│  • Sends new state each round                               │
│  • Tracks score & leaderboard                               │
└─────────────────────────────────────────────────────────────┘
```

## Component Details

### bot.py (Main Controller)
- **Responsibilities**:
  - WebSocket connection management
  - Game loop coordination
  - Map data caching
  - Action decision orchestration
  - Round-by-round state updates

- **Key Methods**:
  - `update_map_data()` - Extract walls/shelves from state
  - `get_occupied_positions()` - Track bot positions
  - `decide_bot_action()` - Individual bot decision
  - `decide_actions()` - Coordinate all bots
  - `play()` - Main async game loop

### strategy.py (Multi-Agent Planning)
- **Responsibilities**:
  - Bot coordination
  - Task assignment
  - Inventory optimization
  - Order prioritization

- **Key Components**:
  - `BotCoordinator` - Prevents duplicate item targeting
  - `calculate_needed_items()` - Parse order requirements
  - `find_nearest_item()` - Item selection with coordination
  - `should_deliver()` - Delivery timing logic
  - `assign_bot_roles()` - Role-based task distribution

### pathfinding.py (Navigation)
- **Responsibilities**:
  - Obstacle avoidance
  - Shortest path calculation
  - Adjacent position finding (for pickups)

- **Key Functions**:
  - `get_next_move()` - BFS pathfinding to target
  - `find_adjacent_walkable()` - Find valid pickup positions
  - `get_move_towards_adjacent()` - Navigate to pickup range

## Data Flow

```
Round N:
  1. Server sends game_state (JSON)
         ↓
  2. bot.py parses state
         ↓
  3. strategy.py calculates needed items & assigns roles
         ↓
  4. For each bot:
         ↓
     4a. Determine action (deliver/collect/wait)
         ↓
     4b. pathfinding.py calculates next move
         ↓
     4c. Generate action dict
         ↓
  5. Send all actions to server (JSON)
         ↓
  6. Server validates & updates state
         ↓
  7. Repeat for round N+1
```

## Decision Tree

```
For each bot:
  │
  ├─> Has useful items & (inventory full OR at dropoff)?
  │   ├─> YES: At dropoff? ──> drop_off
  │   │                   └──> move to dropoff
  │   │
  │   └─> NO: Inventory full?
  │       ├─> YES: move to dropoff / drop_off
  │       │
  │       └─> NO: Active order needs items?
  │           ├─> YES: Find nearest needed item
  │           │        ├─> Adjacent? ──> pick_up
  │           │        └─> Not adjacent ──> move towards
  │           │
  │           └─> NO: Preview order available?
  │               ├─> YES: Find nearest preview item
  │               │        └─> (same as above)
  │               │
  │               └─> NO: wait
```

## State Management

### Per-Round State (Reset each round)
- Bot assignments (which bot → which item)
- Targeted items set
- Occupied positions

### Persistent State (Cached)
- Grid dimensions
- Wall positions
- Shelf positions

### Server-Provided State
- Current round number
- Bot positions & inventories
- Item locations
- Active & preview orders
- Score

## Coordination Strategy

```
BotCoordinator tracks:
  bot_assignments: {bot_id: item_id}
  targeted_items: {item_id, ...}

When bot A selects item X:
  1. Check if X in targeted_items
  2. If yes: skip and find another item
  3. If no: assign X to bot A
  4. Add X to targeted_items

Result: No two bots target same item
```

## Performance Characteristics

### Time Complexity
- BFS pathfinding: O(width × height) per bot per round
- Item selection: O(items × bots) per round
- Total per round: O(bots × (width × height + items))

### Space Complexity
- Map storage: O(width × height)
- Visited set (BFS): O(width × height)
- State cache: O(1)

### Optimization Opportunities
1. A* instead of BFS: O(log(width × height)) with priority queue
2. Spatial indexing for items: O(log(items)) lookup
3. Zone-based assignment: O(items/zones) per bot
4. Path caching: Reuse paths if target unchanged

## Scalability by Difficulty

| Difficulty | Bots | Grid | Complexity | Strategy |
|------------|------|------|------------|----------|
| Easy       | 1    | 12×10 | O(120) | Simple greedy |
| Medium     | 3    | 16×12 | O(576) | Basic coordination |
| Hard       | 5    | 22×14 | O(1540) | Zone assignment |
| Expert     | 10   | 28×18 | O(5040) | Role specialization |
| Nightmare  | 20   | 30×18 | O(10800) | Advanced orchestration |

*Complexity = bots × (grid cells + ~items)*

## Extension Points

To improve the bot, focus on:

1. **strategy.py**:
   - Better role assignment
   - Order prioritization
   - Pre-fetching logic

2. **pathfinding.py**:
   - A* algorithm
   - Multi-stop routing
   - Collision prediction

3. **bot.py**:
   - Adaptive timeouts
   - Performance monitoring
   - Failure recovery
