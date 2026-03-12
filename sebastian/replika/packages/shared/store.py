"""
Felles lagring: beste bot per difficulty, kart fra ekte API.
Brukes av både API (live/WS), lokaltrening og RL – så programmet snakker sammen.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPLIKA_ROOT = Path(__file__).resolve().parent.parent.parent
DATA_DIR = REPLIKA_ROOT / "data"
BEST_BOTS_DIR = DATA_DIR / "best_bots"
MAPS_FROM_API_DIR = DATA_DIR / "maps_from_api"


def _ensure_dirs() -> None:
    BEST_BOTS_DIR.mkdir(parents=True, exist_ok=True)
    MAPS_FROM_API_DIR.mkdir(parents=True, exist_ok=True)


def _today_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def get_best_metadata_path(difficulty: str) -> Path:
    _ensure_dirs()
    return BEST_BOTS_DIR / difficulty / "metadata.json"


def get_best_score(difficulty: str) -> int:
    """Hent beste score for difficulty (–1 hvis ingen)."""
    p = get_best_metadata_path(difficulty)
    if not p.exists():
        return -1
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return int(data.get("score", -1))
    except Exception:
        return -1


def set_best_score(
    difficulty: str,
    score: int,
    source: str = "live",
    extra: dict[str, Any] | None = None,
) -> bool:
    """
    Oppdater beste score og metadata hvis score er bedre.
    Returnerer True hvis vi oppdaterte.
    """
    _ensure_dirs()
    (BEST_BOTS_DIR / difficulty).mkdir(parents=True, exist_ok=True)
    p = get_best_metadata_path(difficulty)
    prev = get_best_score(difficulty)
    if score <= prev:
        return False
    data = {
        "score": score,
        "source": source,
        "updated_at": datetime.now(timezone.utc).isoformat(),
        **(extra or {}),
    }
    p.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return True


def get_best_policy_kind(difficulty: str) -> str:
    """'baseline' eller 'rl' (RL-modell path). Foreløpig alltid baseline."""
    p = BEST_BOTS_DIR / difficulty / "policy_kind.txt"
    if p.exists():
        return p.read_text(encoding="utf-8").strip() or "baseline"
    return "baseline"


def set_best_policy_kind(difficulty: str, kind: str) -> None:
    (BEST_BOTS_DIR / difficulty).mkdir(parents=True, exist_ok=True)
    (BEST_BOTS_DIR / difficulty / "policy_kind.txt").write_text(kind, encoding="utf-8")


def get_map_from_api_path(difficulty: str, date_iso: str | None = None) -> Path | None:
    """Path til dagens (eller gitt dato) API-kart for difficulty."""
    date_iso = date_iso or _today_iso()
    p = MAPS_FROM_API_DIR / f"{difficulty}_{date_iso}.json"
    return p if p.exists() else None


def get_map_updated_at(difficulty: str) -> str | None:
    """
    Siste oppdateringsdato for API-kart for denne difficulty.
    Én per dag – nullstilles 00:00. Returnerer YYYY-MM-DD eller None.
    """
    d = MAPS_FROM_API_DIR
    if not d.exists():
        return None
    prefix = f"{difficulty}_"
    best: str | None = None
    for f in d.iterdir():
        if f.suffix == ".json" and f.stem.startswith(prefix):
            date_part = f.stem[len(prefix):]
            if len(date_part) == 10 and date_part <= (_today_iso() or "9999-99-99"):
                if best is None or date_part > best:
                    best = date_part
    return best


def save_map_from_api(
    difficulty: str,
    item_positions: list[tuple[tuple[int, int], str]],
    order_sequence: list[list[str]],
    grid_width: int,
    grid_height: int,
    walls: list[list[int]] | None = None,
) -> str:
    """
    Lagre kart fra ekte API. Én fil per dag per difficulty – overskriver ikke samme dag.
    Returnerer dato (YYYY-MM-DD) som ble brukt.
    """
    _ensure_dirs()
    date_iso = _today_iso()
    p = MAPS_FROM_API_DIR / f"{difficulty}_{date_iso}.json"
    # Ikke overskriv flere ganger samme dag – bruk eksisterende hvis samme dag
    if p.exists():
        return date_iso
    from .constants import DIFFICULTIES
    spec = DIFFICULTIES.get(difficulty, DIFFICULTIES["medium"])
    payload = {
        "difficulty": difficulty,
        "width": grid_width,
        "height": grid_height,
        "walls": walls or [],
        "items": [{"id": f"item_{i}", "type": t, "position": [pos[0], pos[1]]} for i, (pos, t) in enumerate(item_positions)],
        "order_stream": order_sequence,
        "initial_orders": [],
        "drop_off": [1, grid_height - 2],
        "drop_off_zones": [[1, grid_height - 2]],
        "map_updated_at": date_iso,
        "source": "api",
    }
    p.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return date_iso


def load_scenario_for_difficulty(difficulty: str, fallback_scenario_path: Path | None = None) -> dict[str, Any] | None:
    """
    Last scenario for spill: først dagens API-kart (hvis finnes), ellers fallback.
    Returnerer scenario-dict eller None (da må engine bruke generert kart).
    """
    p = get_map_from_api_path(difficulty)
    if p:
        return json.loads(p.read_text(encoding="utf-8"))
    if fallback_scenario_path and fallback_scenario_path.exists():
        return json.loads(fallback_scenario_path.read_text(encoding="utf-8"))
    return None
