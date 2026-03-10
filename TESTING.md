# Testing Guide

## Quick Test

To test your bot:

1. Get a WebSocket token from [dev.ainm.no/challenge](https://dev.ainm.no/challenge)
2. Run the bot:
   ```bash
   python3 bot.py "wss://game-dev.ainm.no/ws?token=YOUR_TOKEN"
   ```

## What to Expect

The bot will print:
- Connection status
- Round progress (every 10 rounds)
- Final game results (score, items delivered, orders completed)

Example output:
```
Connecting to wss://game-dev.ainm.no/ws?token=...
Connected! Waiting for game state...
Round 0/300 | Score: 0
Round 10/300 | Score: 8
Round 20/300 | Score: 17
...
============================================================
GAME OVER!
============================================================
Final Score: 47
Rounds Used: 200
Items Delivered: 22
Orders Completed: 5
============================================================
```

## Debugging Tips

### 1. Check Bot Movement
Add debug prints in `bot.py` to see what each bot is doing:

```python
# In decide_bot_action(), after deciding action:
print(f"Bot {bot_id} at {bot['position']}: {action['action']}")
```

### 2. Visualize Needed Items
Add debug prints to see what items are needed:

```python
# In decide_actions():
needed = calculate_needed_items(active_order)
print(f"Round {state['round']}: Need {needed}")
```

### 3. Track Inventory
Print what each bot is carrying:

```python
# In decide_actions():
for bot in state["bots"]:
    print(f"Bot {bot['id']} inventory: {bot['inventory']}")
```

### 4. Common Issues

**Bot not moving:**
- Check if walls are blocking the path
- Check if other bots are in the way
- Verify pathfinding is returning valid moves

**Bot not picking up items:**
- Verify bot is adjacent (Manhattan distance = 1) to shelf
- Check if inventory is full (max 3 items)
- Ensure item_id exists in the items list

**Bot not delivering:**
- Verify bot is standing ON the drop-off zone (not just adjacent)
- Check if bot has items in inventory
- Ensure active order exists

### 5. Test on Easy First

Start with the Easy difficulty (1 bot, 12×10 grid) to verify basic functionality before scaling to multiple bots.

## Rate Limits

Remember:
- 60 second cooldown between games
- Max 40 games per hour
- Max 300 games per day per team

## Improving Your Score

After basic testing works, try:

1. **Better pathfinding**: Use A* instead of BFS for efficiency
2. **Smarter coordination**: Assign bots to different zones of the map
3. **Order prioritization**: Focus on nearly-complete orders first
4. **Pre-fetching**: Start collecting preview order items early
5. **Collision avoidance**: Better handling of bot-to-bot blocking
