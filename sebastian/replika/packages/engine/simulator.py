"""
Hovedmotor: reset, step, serialisering. Støtter nivå-filer og ekte API-injeksjon.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from replika.packages.shared.protocol import game_state_to_dict
from replika.packages.shared.types import GameState
from replika.packages.engine.generator import (
    build_state_from_scenario,
    build_state_from_difficulty,
    load_scenario_json,
)
from replika.packages.engine.rules import apply_step


class GroceryEngine:
    """
    Game engine: reset, step, serialize.
    Kan lastes fra difficulty, scenario-fil, eller custom item_positions + order_sequence.
    """

    def __init__(
        self,
        difficulty: str = "medium",
        seed: int = 42,
        scenario_path: str | Path | None = None,
        item_positions: list[tuple[tuple[int, int], str]] | None = None,
        order_sequence: list[list[str]] | None = None,
    ):
        self.difficulty = difficulty
        self.seed = seed
        self.scenario_path = Path(scenario_path) if scenario_path else None
        self.item_positions = item_positions
        self.order_sequence = order_sequence
        self._state: GameState | None = None
        self._remaining_order_stream: list[list[str]] = []

    def reset(self, scenario_dict: dict[str, Any] | None = None) -> GameState:
        """Reset til start; returnerer initial state. scenario_dict overstyrer (f.eks. fra API/store)."""
        self._remaining_order_stream = []
        if scenario_dict is not None:
            if scenario_dict.get("order_stream"):
                self._remaining_order_stream = [list(x) for x in list(scenario_dict.get("order_stream", []))]
            self._state = build_state_from_scenario(scenario_dict, seed=self.seed)
            if self._remaining_order_stream:
                self._remaining_order_stream = self._remaining_order_stream[2:]
            return self._state
        if self.scenario_path and self.scenario_path.exists():
            scenario = load_scenario_json(self.scenario_path)
            if scenario.get("order_stream"):
                self._remaining_order_stream = [list(x) for x in list(scenario.get("order_stream", []))]
            self._state = build_state_from_scenario(scenario, seed=self.seed)
            if self._remaining_order_stream:
                self._remaining_order_stream = self._remaining_order_stream[2:]
        else:
            if self.order_sequence:
                self._remaining_order_stream = [list(x) for x in list(self.order_sequence)]
            self._state = build_state_from_difficulty(
                self.difficulty,
                self.seed,
                item_positions=self.item_positions,
                order_sequence=self.order_sequence,
            )
            if self._remaining_order_stream:
                self._remaining_order_stream = self._remaining_order_stream[2:]
        return self._state

    def step(self, actions: list[dict[str, Any]]) -> tuple[GameState, dict[str, Any], bool]:
        """
        Utfør én runde. Returnerer (next_state, info, done).
        Ved order_completed legges ny preview-order til.
        """
        if self._state is None:
            self.reset()
        state = self._state
        next_state, info, done = apply_step(state, actions)

        # Legg til ny preview-order når active er fullført (fjernet i rules)
        if info.get("order_completed") and len(next_state.orders) < 2:
            from replika.packages.shared.types import Order
            from replika.packages.shared.constants import DIFFICULTIES, ITEM_POOL
            import random
            if self._remaining_order_stream:
                req = [str(x) for x in self._remaining_order_stream.pop(0)]
            else:
                spec = DIFFICULTIES.get(self.difficulty, DIFFICULTIES["medium"])
                lo, hi = spec["order_size"]
                rng = random.Random(self.seed + next_state.round)
                n = rng.randint(lo, hi)
                pool = ITEM_POOL[: spec["item_types"]]
                req = [rng.choice(pool) for _ in range(n)]
            next_state.orders.append(
                Order(id=f"order_{next_state.round}", items_required=req, items_delivered=[], complete=False, status="preview")
            )
        if next_state.orders:
            next_state.orders[0].status = "active"

        self._state = next_state
        return next_state, info, done

    def serialize_state(self) -> dict[str, Any]:
        """Til WebSocket/JSON."""
        if self._state is None:
            self.reset()
        return game_state_to_dict(self._state)

    @property
    def state(self) -> GameState | None:
        return self._state

    @property
    def bot_count(self) -> int:
        if self._state is None:
            return 0
        return len(self._state.bots)
