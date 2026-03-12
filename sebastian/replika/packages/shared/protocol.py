"""
WebSocket- og API-protokoll – felles format server <-> klient.
"""
from __future__ import annotations

from typing import Any


def game_state_to_dict(state: Any) -> dict[str, Any]:
    """Serialiser GameState til JSON-vennlig dict for WebSocket."""
    return {
        "type": "game_state",
        "round": state.round,
        "max_rounds": state.max_rounds,
        "grid": {
            "width": state.grid.width,
            "height": state.grid.height,
            "walls": [[x, y] for x, y in state.grid.walls],
        },
        "bots": [
            {"id": b.id, "position": list(b.position), "inventory": list(b.inventory)}
            for b in state.bots
        ],
        "items": [
            {"id": i.id, "type": i.type, "position": list(i.position), "reserved_by": i.reserved_by}
            for i in state.items
        ],
        "orders": [
            {
                "id": o.id,
                "items_required": list(o.items_required),
                "items_delivered": list(o.items_delivered),
                "complete": o.complete,
                "status": o.status,
            }
            for o in state.orders
        ],
        "drop_off": list(state.drop_off_zones[0]) if state.drop_off_zones else [0, 0],
        "drop_off_zones": [list(z) for z in state.drop_off_zones],
        "score": state.score,
    }


def parse_actions(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """Hent actions fra klient-payload."""
    return payload.get("actions", [])
