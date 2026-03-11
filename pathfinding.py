"""A* and BFS pathfinding for navigating the grocery store grid."""

import heapq
import json
import time
from collections import deque
from typing import Dict, List, Tuple, Set, Optional

# #region agent log
def _dbg_pf(loc: str, msg: str, data: dict):
    try:
        with open("/Users/tonne/NM-AI-Pregame/.cursor/debug-c8f63b.log", "a") as f:
            f.write(json.dumps({"id": f"log_{int(time.time()*1000)}", "timestamp": int(time.time()*1000), "location": loc, "message": msg, "data": data}) + "\n")
    except Exception:
        pass
# #endregion


def get_next_move_astar(
    start_pos: Tuple[int, int],
    target_pos: Tuple[int, int],
    walls: Set[Tuple[int, int]],
    shelves: Set[Tuple[int, int]],
    occupied: Set[Tuple[int, int]],
    width: int,
    height: int,
) -> Optional[str]:
    """
    Find the next move to get from start_pos to target_pos using A* algorithm.
    Faster than BFS due to heuristic guidance.
    
    Args:
        start_pos: Current position (x, y)
        target_pos: Target position (x, y)
        walls: Set of wall positions
        shelves: Set of shelf positions (not walkable)
        occupied: Set of positions occupied by other bots
        width: Grid width
        height: Grid height
    
    Returns:
        One of: "move_up", "move_down", "move_left", "move_right", or None if no path
    """
    if start_pos == target_pos:
        return None
    
    # Priority queue: (f_score, counter, pos, path)
    # f = g + h (cost + heuristic)
    # counter prevents comparison of tuples
    counter = 0
    heap = [(0, counter, start_pos, [])]
    visited = {start_pos: 0}  # pos -> best g_score
    
    while heap:
        f, _, (x, y), path = heapq.heappop(heap)
        
        # Found target
        if (x, y) == target_pos:
            # #region agent log
            first_move = path[0] if path else None
            _dbg_pf("pathfinding.py:astar_result", "A* found path", {"first_move": first_move, "target_pos": list(target_pos), "path_len": len(path)})
            # #endregion
            return path[0] if path else None
        
        # Try all 4 directions
        for dx, dy, move in [(0, -1, "move_up"), (0, 1, "move_down"), 
                              (-1, 0, "move_left"), (1, 0, "move_right")]:
            nx, ny = x + dx, y + dy
            next_pos = (nx, ny)
            
            # Check bounds
            if nx < 0 or nx >= width or ny < 0 or ny >= height:
                continue
            
            # Check obstacles
            if next_pos in walls or next_pos in shelves:
                continue
            
            # Avoid occupied cells for the entire path (no bots in the way)
            if next_pos in occupied:
                continue
            
            # Calculate new g_score (cost from start)
            new_g = len(path) + 1
            
            # Skip if visited with better or equal score
            if next_pos in visited and visited[next_pos] <= new_g:
                continue
            
            visited[next_pos] = new_g
            
            # Calculate heuristic (Manhattan distance to target)
            h = abs(nx - target_pos[0]) + abs(ny - target_pos[1])
            new_f = new_g + h
            new_path = path + [move]
            
            counter += 1
            heapq.heappush(heap, (new_f, counter, next_pos, new_path))
    
    # No path found
    return None


# Backward compatibility alias - points to A* implementation
get_next_move = get_next_move_astar


def get_next_move_bfs(
    start_pos: Tuple[int, int],
    target_pos: Tuple[int, int],
    walls: Set[Tuple[int, int]],
    shelves: Set[Tuple[int, int]],
    occupied: Set[Tuple[int, int]],
    width: int,
    height: int,
) -> Optional[str]:
    """
    Find the next move to get from start_pos to target_pos using BFS.
    
    Args:
        start_pos: Current position (x, y)
        target_pos: Target position (x, y)
        walls: Set of wall positions
        shelves: Set of shelf positions (not walkable)
        occupied: Set of positions occupied by other bots
        width: Grid width
        height: Grid height
    
    Returns:
        One of: "move_up", "move_down", "move_left", "move_right", or None if no path
    """
    if start_pos == target_pos:
        return None
    
    # BFS to find shortest path
    queue = deque([(start_pos, [])])
    visited = {start_pos}
    
    while queue:
        (x, y), path = queue.popleft()
        
        # Try all 4 directions
        for dx, dy, move in [(0, -1, "move_up"), (0, 1, "move_down"), 
                              (-1, 0, "move_left"), (1, 0, "move_right")]:
            nx, ny = x + dx, y + dy
            next_pos = (nx, ny)
            
            # Check bounds
            if nx < 0 or nx >= width or ny < 0 or ny >= height:
                continue
            
            # Check obstacles
            if next_pos in walls or next_pos in shelves:
                continue
            
            # Check if already visited
            if next_pos in visited:
                continue
            
            # Avoid occupied cells for the entire path (no bots in the way)
            if next_pos in occupied:
                continue
            
            visited.add(next_pos)
            new_path = path + [move]
            
            # Found target
            if next_pos == target_pos:
                return new_path[0] if new_path else None
            
            queue.append((next_pos, new_path))
    
    # No path found
    return None


def bfs_distances_from_source(
    source_pos: Tuple[int, int],
    walls: Set[Tuple[int, int]],
    shelves: Set[Tuple[int, int]],
    width: int,
    height: int,
) -> Dict[Tuple[int, int], int]:
    """
    Return distances from source to all reachable walkable cells.
    Used for offline map analysis (no occupied cells).
    """
    result: Dict[Tuple[int, int], int] = {source_pos: 0}
    queue = deque([(source_pos, 0)])
    while queue:
        (x, y), dist = queue.popleft()
        for dx, dy in [(0, -1), (0, 1), (-1, 0), (1, 0)]:
            nx, ny = x + dx, y + dy
            next_pos = (nx, ny)
            if nx < 0 or nx >= width or ny < 0 or ny >= height:
                continue
            if next_pos in walls or next_pos in shelves:
                continue
            if next_pos in result:
                continue
            result[next_pos] = dist + 1
            queue.append((next_pos, dist + 1))
    return result


def _count_free_neighbors(
    pos: Tuple[int, int],
    walls: Set[Tuple[int, int]],
    shelves: Set[Tuple[int, int]],
    occupied: Set[Tuple[int, int]],
    width: int,
    height: int,
) -> int:
    """Count walkable neighbors (not wall, shelf, or occupied). Used to avoid dead ends."""
    x, y = pos
    count = 0
    for dx, dy in [(0, -1), (0, 1), (-1, 0), (1, 0)]:
        nx, ny = x + dx, y + dy
        if 0 <= nx < width and 0 <= ny < height:
            p = (nx, ny)
            if p not in walls and p not in shelves and p not in occupied:
                count += 1
    return count


def find_adjacent_walkable(
    target_pos: Tuple[int, int],
    walls: Set[Tuple[int, int]],
    shelves: Set[Tuple[int, int]],
    width: int,
    height: int,
) -> List[Tuple[int, int]]:
    """
    Find all walkable positions adjacent to target (for picking up items from shelves).
    
    Args:
        target_pos: The shelf position
        walls: Set of wall positions
        shelves: Set of shelf positions
        width: Grid width
        height: Grid height
    
    Returns:
        List of walkable adjacent positions
    """
    tx, ty = target_pos
    adjacent = []
    
    for dx, dy in [(0, -1), (0, 1), (-1, 0), (1, 0)]:
        nx, ny = tx + dx, ty + dy
        
        # Check bounds
        if nx < 0 or nx >= width or ny < 0 or ny >= height:
            continue
        
        # Check if walkable (not wall, not shelf)
        pos = (nx, ny)
        if pos not in walls and pos not in shelves:
            adjacent.append(pos)
    
    return adjacent


def get_move_towards_adjacent(
    start_pos: Tuple[int, int],
    target_pos: Tuple[int, int],
    walls: Set[Tuple[int, int]],
    shelves: Set[Tuple[int, int]],
    occupied: Set[Tuple[int, int]],
    width: int,
    height: int,
) -> Optional[str]:
    """
    Get next move to reach a position adjacent to target (for picking up items).
    Uses A* for optimal pathfinding to the closest reachable adjacent position.
    
    Args:
        start_pos: Current position
        target_pos: Target shelf position
        walls: Set of wall positions
        shelves: Set of shelf positions
        occupied: Set of positions occupied by other bots
        width: Grid width
        height: Grid height
    
    Returns:
        Next move action or None
    """
    # Check if already adjacent
    sx, sy = start_pos
    tx, ty = target_pos
    if abs(sx - tx) + abs(sy - ty) == 1:
        return None
    
    # Find all walkable positions adjacent to target
    adjacent_positions = find_adjacent_walkable(target_pos, walls, shelves, width, height)
    
    if not adjacent_positions:
        return None
    
    # Find best adjacent: shortest path; tie-break by most free neighbors (avoid dead ends)
    candidates = []
    for adj_pos in adjacent_positions:
        move = get_next_move_astar(start_pos, adj_pos, walls, shelves, occupied, width, height)
        if move:
            path_length = _get_path_length_astar(start_pos, adj_pos, walls, shelves, occupied, width, height)
            if path_length is not None:
                num_free = _count_free_neighbors(adj_pos, walls, shelves, occupied, width, height)
                candidates.append((path_length, -num_free, move))
    if not candidates:
        return None
    candidates.sort(key=lambda c: (c[0], c[1]))
    return candidates[0][2]


def _get_path_length_astar(
    start_pos: Tuple[int, int],
    target_pos: Tuple[int, int],
    walls: Set[Tuple[int, int]],
    shelves: Set[Tuple[int, int]],
    occupied: Set[Tuple[int, int]],
    width: int,
    height: int,
) -> Optional[int]:
    """
    Get the length of the shortest path using A*.
    
    Returns:
        Path length or None if no path exists
    """
    if start_pos == target_pos:
        return 0
    
    counter = 0
    heap = [(0, counter, start_pos, 0)]  # (f_score, counter, pos, g_score)
    visited = {start_pos: 0}
    
    while heap:
        f, _, (x, y), g = heapq.heappop(heap)
        
        if (x, y) == target_pos:
            return g
        
        for dx, dy in [(0, -1), (0, 1), (-1, 0), (1, 0)]:
            nx, ny = x + dx, y + dy
            next_pos = (nx, ny)
            
            if nx < 0 or nx >= width or ny < 0 or ny >= height:
                continue
            
            if next_pos in walls or next_pos in shelves:
                continue
            
            if g == 0 and next_pos in occupied:
                continue
            
            new_g = g + 1
            
            if next_pos in visited and visited[next_pos] <= new_g:
                continue
            
            visited[next_pos] = new_g
            h = abs(nx - target_pos[0]) + abs(ny - target_pos[1])
            new_f = new_g + h
            
            counter += 1
            heapq.heappush(heap, (new_f, counter, next_pos, new_g))
    
    return None
