"""
Pydantic-schemas for Replika API (validering av actions, start-params).
"""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

ActionName = Literal["move_up", "move_down", "move_left", "move_right", "pick_up", "drop_off", "wait"]


class ActionSchema(BaseModel):
    bot: int
    action: ActionName = "wait"
    item_id: str | None = None


class ActionsPayload(BaseModel):
    actions: list[dict[str, Any]] = Field(default_factory=list)


class StartGameParams(BaseModel):
    difficulty: str = "medium"
    seed: int = 42
    scenario_path: str | None = None
