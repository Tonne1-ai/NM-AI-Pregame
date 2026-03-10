# Quick Reference Guide

## Commands

### Setup
```bash
pip3 install -r requirements.txt
```

### Run Bot
```bash
python3 bot.py "wss://game-dev.ainm.no/ws?token=YOUR_TOKEN"
```

## Game Mechanics Cheat Sheet

### Coordinate System
- Origin `(0,0)` = top-left
- X increases right, Y increases down

### Actions
| Action | Description | Requirements |
|--------|-------------|--------------|
| `move_up` | Move one cell up (y-1) | Not blocked by wall/shelf/bot |
| `move_down` | Move one cell down (y+1) | Not blocked by wall/shelf/bot |
| `move_left` | Move one cell left (x-1) | Not blocked by wall/shelf/bot |
| `move_right` | Move one cell right (x+1) | Not blocked by wall/shelf/bot |
| `pick_up` | Pick up item from shelf | Adjacent (distance=1), inventory<3 |
| `drop_off` | Deliver items | Standing ON drop-off zone |
| `wait` | Do nothing | Always valid |

### Scoring
```
Score = (items_delivered × 1) + (orders_completed × 5)
```

### Game Flow
1. Connect to WebSocket with token
2. Receive `game_state` message
3. Send `actions` within 2 seconds
4. Repeat for max 300 rounds (500 for Nightmare)
5. Receive `game_over` message with final score

## WebSocket Protocol

### Game State Message
```json
{
  "type": "game_state",
  "round": 42,
  "max_rounds": 300,
  "grid": {
    "width": 14,
    "height": 10,
    "walls": [[1,1], [1,2], ...]
  },
  "bots": [
    {"id": 0, "position": [3, 7], "inventory": ["milk"]}
  ],
  "items": [
    {"id": "item_0", "type": "milk", "position": [2, 1]}
  ],
  "orders": [
    {
      "id": "order_0",
      "items_required": ["milk", "bread", "eggs"],
      "items_delivered": ["milk"],
      "complete": false,
      "status": "active"
    }
  ],
  "drop_off_zones": [[6, 9]],
  "score": 12
}
```

### Action Response
```json
{
  "actions": [
    {"bot": 0, "action": "move_up"},
    {"bot": 1, "action": "pick_up", "item_id": "item_3"},
    {"bot": 2, "action": "drop_off"}
  ]
}
```

### Game Over Message
```json
{
  "type": "game_over",
  "score": 47,
  "rounds_used": 200,
  "items_delivered": 22,
  "orders_completed": 5
}
```

## Strategy Quick Tips

1. **Inventory Management**: Max 3 items per bot
2. **Sequential Orders**: Complete active order before next activates
3. **Coordination**: Avoid multiple bots targeting same item
4. **Delivery Priority**: Deliver when inventory full or at drop-off
5. **Pre-fetching**: Start collecting preview order items early
6. **Pathfinding**: Use BFS/A* to navigate around obstacles

## Common Pitfalls

❌ **Wrong**: Moving to shelf position (not walkable)
✅ **Right**: Move adjacent to shelf, then pick_up

❌ **Wrong**: Delivering when adjacent to drop-off
✅ **Right**: Move ONTO drop-off zone, then drop_off

❌ **Wrong**: All bots targeting the same item
✅ **Right**: Coordinate to target different items

❌ **Wrong**: Picking up items not in active order
✅ **Right**: Focus on needed items (or preview order)

## Testing Workflow

1. Start with **Easy** (1 bot) to verify basic logic
2. Test on **Medium** (3 bots) for coordination
3. Scale to **Hard** (5 bots) for multi-agent planning
4. Optimize for **Expert** (10 bots) and **Nightmare** (20 bots)

## Getting Help

- Check [TESTING.md](TESTING.md) for debugging tips
- Read [STRATEGY.md](STRATEGY.md) for improvement ideas
- Review challenge docs at the MCP server

## Rate Limits

- **60s** cooldown between games
- **40** games/hour max
- **300** games/day max per team

## Competition Timeline

- **Pre-competition**: Feb 20 - Mar 16, 2026 (Grocery Bot warm-up)
- **Main competition**: Mar 19-22, 2026 (CV, NLP, ML tasks)

Good luck! 🚀
