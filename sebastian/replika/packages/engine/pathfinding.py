"""
BFS/A* pathfinding – naboer, sti, nærmeste drop zone, pickup-celler.
"""
from __future__ import annotations

from collections import deque
from typing import Any

from replika.packages.shared.types import Grid


def in_bounds(x: int, y: int, width: int, height: int) -> bool:
    return 0 <= x < width and 0 <= y < height


def neighbors(pos: tuple[int, int], grid: Grid) -> list[tuple[int, int]]:
    x, y = pos
    out = []
    for dx, dy in [(0, -1), (0, 1), (-1, 0), (1, 0)]:
        nx, ny = x + dx, y + dy
        if in_bounds(nx, ny, grid.width, grid.height) and (nx, ny) not in grid.walls:
            out.append((nx, ny))
    return out


def bfs_path(
    start: tuple[int, int],
    goal: tuple[int, int],
    blocked: set[tuple[int, int]],
    grid: Grid,
    max_steps: int = 500,
) -> list[tuple[int, int]] | None:
    """Returnerer sti fra start til goal (inkl. start og goal), eller None."""
    if start == goal:
        return [start]
    queue: deque[tuple[tuple[int, int], list[tuple[int, int]]]] = deque([(start, [start])])
    seen = {start}
    while queue and len(queue[0][1]) <= max_steps:
        (x, y), path = queue.popleft()
        for n in neighbors((x, y), grid):
            if n in blocked and n != start:
                continue
            if n in seen:
                continue
            seen.add(n)
            new_path = path + [n]
            if n == goal:
                return new_path
            queue.append((n, new_path))
    return None


def nearest_drop_zone(
    pos: tuple[int, int],
    drop_zones: list[tuple[int, int]],
    blocked: set[tuple[int, int]],
    grid: Grid,
) -> tuple[int, int] | None:
    """Nærmeste drop zone (BFS-dist)."""
    if not drop_zones:
        return None
    best_zone = None
    best_d = 10**9
    for dz in drop_zones:
        path = bfs_path(pos, dz, blocked, grid)
        if path is not None and len(path) < best_d:
            best_d = len(path)
            best_zone = dz
    return best_zone


def adjacent_pickup_cells(item_pos: tuple[int, int], grid: Grid) -> list[tuple[int, int]]:
    """Celler man kan stå på for å plukke opp item (nabo til item, ikke vegg)."""
    return neighbors(item_pos, grid)


def bfs_distances(
    start: tuple[int, int],
    grid: Grid,
    blocked: set[tuple[int, int]] | None = None,
) -> dict[tuple[int, int], int]:
    """Avstand fra start til alle nåbare celler."""
    blocked = blocked or set()
    dist = {start: 0}
    queue: deque[tuple[int, int]] = deque([start])
    while queue:
        (x, y) = queue.popleft()
        d = dist[(x, y)]
        for n in neighbors((x, y), grid):
            if n in blocked and n != start:
                continue
            if n not in dist:
                dist[n] = d + 1
                queue.append(n)
    return dist
