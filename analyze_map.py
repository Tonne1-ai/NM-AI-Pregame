#!/usr/bin/env python3
"""
Offline pathfinding analysis: load map snapshot, compute distances and bottlenecks.
"""

import argparse
import json
import sys
from typing import Dict, Set, Tuple

from pathfinding import (
    bfs_distances_from_source,
    find_adjacent_walkable,
    _count_free_neighbors,
)


def load_map(filepath: str) -> dict:
    """Load game state from JSON file."""
    with open(filepath) as f:
        return json.load(f)


def build_map_data(state: dict) -> tuple:
    """Extract walls, shelves, drop_offs, spawn from state."""
    grid = state["grid"]
    width = grid["width"]
    height = grid["height"]
    walls = set(tuple(p) for p in grid["walls"])
    drop_off_zones = state.get("drop_off_zones") or ([state["drop_off"]] if state.get("drop_off") else [])
    drop_off_set = set(tuple(z) for z in drop_off_zones)
    shelves = set()
    for item in state["items"]:
        pos = tuple(item["position"])
        if pos not in drop_off_set:
            shelves.add(pos)
    spawn = tuple(state["bots"][0]["position"]) if state.get("bots") else (0, 0)
    return walls, shelves, drop_off_zones, spawn, width, height


def analyze(
    walls: Set[Tuple[int, int]],
    shelves: Set[Tuple[int, int]],
    drop_off_zones: list,
    spawn: Tuple[int, int],
    width: int,
    height: int,
) -> dict:
    """Run BFS from drop-offs and spawn, compute min distances and choke points."""
    occupied = set()
    dist_from_drop = []
    for dz in drop_off_zones:
        d = bfs_distances_from_source(
            tuple(dz), walls, shelves, width, height
        )
        dist_from_drop.append(d)

    dist_from_spawn = bfs_distances_from_source(spawn, walls, shelves, width, height)

    # Min distance to any drop-off per cell (union of all cells reachable from any drop-off)
    all_reachable = set()
    for d in dist_from_drop:
        all_reachable.update(d.keys())
    min_dist_to_drop: Dict[Tuple[int, int], int] = {}
    for pos in all_reachable:
        if pos in shelves:
            continue
        best = min(d[pos] for d in dist_from_drop if pos in d)
        min_dist_to_drop[pos] = best

    # Choke points: cells with 1-2 walkable neighbors
    choke: Dict[Tuple[int, int], int] = {}
    for y in range(height):
        for x in range(width):
            pos = (x, y)
            if pos in walls or pos in shelves:
                continue
            n = _count_free_neighbors(pos, walls, shelves, occupied, width, height)
            if n <= 2:
                choke[pos] = n

    # Shelf distances: spawn -> nearest adj to shelf -> shelf
    shelf_distances = []
    for shelf in shelves:
        adj = find_adjacent_walkable(shelf, walls, shelves, width, height)
        if not adj:
            continue
        best_adj_dist = None
        for a in adj:
            if a in dist_from_spawn:
                d = dist_from_spawn[a] + 1
                if best_adj_dist is None or d < best_adj_dist:
                    best_adj_dist = d
        if best_adj_dist is not None:
            shelf_distances.append(best_adj_dist)

    # Spawn to drop-off distances
    spawn_to_drop = []
    for dz in drop_off_zones:
        t = tuple(dz)
        if t in dist_from_spawn:
            spawn_to_drop.append(dist_from_spawn[t])

    return {
        "dist_from_drop": dist_from_drop,
        "dist_from_spawn": dist_from_spawn,
        "min_dist_to_drop": min_dist_to_drop,
        "choke": choke,
        "shelf_distances": shelf_distances,
        "spawn_to_drop": spawn_to_drop,
    }


def print_stats(walls: set, shelves: set, drop_off_zones: list, spawn: tuple, result: dict):
    """Print analysis statistics."""
    print("\n=== Map analysis ===\n")
    print(f"Spawn: {spawn}")
    print(f"Drop-offs: {drop_off_zones}")
    print(f"Walls: {len(walls)}, Shelves: {len(shelves)}")

    sd = result["shelf_distances"]
    if sd:
        print(f"\nSpawn -> shelf (round-trip start): min={min(sd)}, max={max(sd)}, avg={sum(sd)/len(sd):.1f}")

    std = result["spawn_to_drop"]
    if std:
        print(f"Spawn -> drop-off: min={min(std)}, max={max(std)}")

    mdt = result["min_dist_to_drop"]
    if mdt:
        vals = list(mdt.values())
        print(f"Walkable cells: {len(vals)}")
        print(f"Dist to nearest drop-off: min={min(vals)}, max={max(vals)}, avg={sum(vals)/len(vals):.1f}")

    choke = result["choke"]
    choke_1 = sum(1 for n in choke.values() if n == 1)
    choke_2 = sum(1 for n in choke.values() if n == 2)
    print(f"\nChoke points: 1 neighbor (dead end)={choke_1}, 2 neighbors (corridor)={choke_2}")


def print_ascii_map(
    walls: set,
    shelves: set,
    drop_off_zones: list,
    spawn: tuple,
    result: dict,
    width: int,
    height: int,
):
    """Print ASCII map with walls, shelves, drop-offs, spawn, distances and choke markers."""
    print("\n=== ASCII map ===\n")
    print("  # = wall, S = shelf, D = drop-off, * = spawn")
    print("  Digits 0-9 = distance to nearest drop-off (mod 10)")
    print("  . = corridor (2 neighbors), ! = dead end (1 neighbor)\n")

    min_dist = result["min_dist_to_drop"]
    choke = result["choke"]
    drop_set = set(tuple(z) for z in drop_off_zones)

    for y in range(height):
        row = []
        for x in range(width):
            pos = (x, y)
            if pos in walls:
                row.append("#")
            elif pos in shelves:
                row.append("S")
            elif pos in drop_set:
                row.append("D")
            elif pos == spawn:
                row.append("*")
            elif pos in choke:
                if choke[pos] == 1:
                    row.append("!")
                else:
                    row.append(".")
            elif pos in min_dist:
                d = min_dist[pos] % 10
                row.append(str(d))
            else:
                row.append(" ")
        print("".join(row))

    print()


def main():
    parser = argparse.ArgumentParser(description="Offline map analysis for pathfinding")
    parser.add_argument("--file", "-f", default="map_snapshot.json", help="Path to map snapshot JSON")
    parser.add_argument("--no-map", action="store_true", help="Skip ASCII map output")
    args = parser.parse_args()

    try:
        state = load_map(args.file)
    except FileNotFoundError:
        print(f"Error: {args.file} not found. Run capture_map.py first to capture a map.")
        sys.exit(1)


    walls, shelves, drop_off_zones, spawn, width, height = build_map_data(state)
    result = analyze(walls, shelves, drop_off_zones, spawn, width, height)

    print_stats(walls, shelves, drop_off_zones, spawn, result)
    if not args.no_map:
        print_ascii_map(walls, shelves, drop_off_zones, spawn, result, width, height)


if __name__ == "__main__":
    main()
