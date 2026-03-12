"""
Kjør lokalt med baseline; bruker store for kart (API-kart hvis tilgjengelig).
Oppdaterer automatisk beste score for difficulty ved bedre resultat.
Bruk: fra repo-root: python replika/run_local.py
"""
from __future__ import annotations

import sys
from pathlib import Path

REPLIKA_ROOT = Path(__file__).resolve().parent
REPO_ROOT = REPLIKA_ROOT.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from replika.packages.engine.simulator import GroceryEngine
from replika.packages.engine.baseline_bot import choose_baseline_actions
from replika.packages.shared.store import (
    load_scenario_for_difficulty,
    get_best_score,
    set_best_score,
    get_map_updated_at,
)

SEB_SCENARIOS = REPO_ROOT / "seb" / "data" / "cache" / "scenarios"  # nivåer fra hovedprosjektet


def main():
    difficulty = "medium"
    scenario_dict = load_scenario_for_difficulty(
        difficulty,
        fallback_scenario_path=SEB_SCENARIOS / f"{difficulty}_latest.json",
    )
    engine = GroceryEngine(difficulty=difficulty, seed=42)
    if scenario_dict is not None:
        engine.reset(scenario_dict=scenario_dict)
        print("Kart: API/store eller seb scenario")
    else:
        engine.reset()
        print("Generert kart")

    map_updated = get_map_updated_at(difficulty)
    if map_updated:
        print("Map oppdatert:", map_updated)
    print("Round", engine.state.round, "Bots", len(engine.state.bots), "Items", len(engine.state.items))

    reservations = {}
    state = engine.state
    while state and state.round < state.max_rounds:
        actions = choose_baseline_actions(state, reservations)
        state, info, done = engine.step(actions)
        if state.round % 50 == 0 or done:
            print("  round", state.round, "score", state.score)
        if done:
            break

    score = state.score if state else 0
    prev_best = get_best_score(difficulty)
    updated = set_best_score(difficulty, score, source="local_training")
    print("Ferdig. Score:", score, "| Beste:", prev_best, "->", get_best_score(difficulty), "(oppdatert)" if updated else "")


if __name__ == "__main__":
    main()
