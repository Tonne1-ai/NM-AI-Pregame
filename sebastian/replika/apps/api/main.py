"""
FastAPI + WebSocket server for Replika.
- Server kjører beste bot (baseline/RL) når klient sender use_baseline.
- Beste score oppdateres automatisk ved bedre resultat (live eller lokaltrening).
- Kart fra ekte API lagres og brukes på riktig difficulty; Map oppdatert vises i UI.
"""
from __future__ import annotations

import asyncio
import json
import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl

import websockets
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse

import sys
REPLIKA_ROOT = Path(__file__).resolve().parent.parent.parent
if str(REPLIKA_ROOT) not in sys.path:
    sys.path.insert(0, str(REPLIKA_ROOT))

from replika.packages.engine.simulator import GroceryEngine
from replika.packages.engine.policy_router import get_actions as get_best_bot_actions
from replika.packages.engine.state import dict_to_game_state
from replika.packages.shared.protocol import game_state_to_dict, parse_actions
from replika.packages.shared.store import (
    get_best_score,
    set_best_score,
    get_best_policy_kind,
    get_map_updated_at,
    load_scenario_for_difficulty,
    save_map_from_api,
)
from replika.packages.shared.constants import DIFFICULTIES, ITEM_POOL

app = FastAPI(title="Replika API")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

# Treningsprogresjon (trådsikker: kun main-tråden skriver under start; treningstråden oppdaterer progress)
_train_progress: dict[str, Any] = {}
_train_stop_event: threading.Event | None = None
_train_thread: threading.Thread | None = None

# Fallback scenario fra seb (samme repo)
SEB_SCENARIOS = REPLIKA_ROOT.parent / "seb" / "data" / "cache" / "scenarios"


def _fallback_scenario_path(difficulty: str) -> Path | None:
    p = SEB_SCENARIOS / f"{difficulty}_latest.json"
    return p if p.exists() else None


@app.get("/", response_class=HTMLResponse)
def root():
    """Infoside – spill-UI åpnes som lokal HTML-fil."""
    return """
    <!DOCTYPE html>
    <html><head><meta charset="utf-8"><title>Replika API</title></head>
    <body style="font-family: system-ui; max-width: 600px; margin: 2rem auto; padding: 1rem;">
      <h1>Replika API</h1>
      <p>Serveren kjører. Bruk spill-UI for å spille:</p>
      <ul>
        <li><a href="/health">/health</a> – sjekk at serveren svarer</li>
        <li><a href="/best">/best</a> – beste score per difficulty</li>
      </ul>
      <p><strong>Spill-UI:</strong> Åpne denne filen i nettleser (dobbelklikk):<br>
        <code>replika/apps/web/index.html</code></p>
      <p>Velg difficulty, klikk «Koble til WS», deretter «Bruk beste bot» eller «Play (auto)».</p>
    </body></html>
    """


@app.get("/health")
def health():
    return {"status": "ok", "service": "replika"}


@app.get("/best")
def get_best():
    """Hent beste score per difficulty (for UI/trening)."""
    return {
        "easy": get_best_score("easy"),
        "medium": get_best_score("medium"),
        "hard": get_best_score("hard"),
        "expert": get_best_score("expert"),
        "nightmare": get_best_score("nightmare"),
    }


@app.get("/api/train/status")
def train_status():
    """Progresjon for «Tren bot»: steg, score, maks score, historikk."""
    return dict(_train_progress)


@app.get("/api/replay/latest")
def replay_latest(difficulty: str = "medium"):
    """Hent siste lagrede kjøring (fra «Lagre denne kjøringen») for å spille av."""
    replay_dir = REPLIKA_ROOT / "data" / "replays"
    if not replay_dir.exists():
        return {"ok": False, "error": "Ingen lagrede kjøringer"}
    prefix = f"{difficulty.strip().lower()}_human_"
    candidates = [f for f in replay_dir.glob("*.json") if f.name.startswith(prefix)]
    if not candidates:
        return {"ok": False, "error": "Ingen lagret kjøring for denne difficulty"}
    latest = max(candidates, key=lambda p: p.stat().st_mtime)
    with open(latest, encoding="utf-8") as f:
        data = json.load(f)
    return {"ok": True, "score": data.get("score", 0), "replay": data.get("replay", [])}


@app.post("/api/train/start")
def train_start(
    difficulty: str = "medium",
    phase: str = "max_score",
    timesteps: int = 100_000,
):
    """
    Start trening i bakgrunn.
    phase: max_score (fase 1 – oppnå maks poeng) eller min_steps (fase 2 – færrest steg).
    """
    global _train_thread, _train_stop_event
    if _train_thread is not None and _train_thread.is_alive():
        return {"ok": False, "error": "Trening kjører allerede"}
    _train_stop_event = threading.Event()
    _train_stop_event.clear()

    from replika.packages.rl.train_runner import run_training

    def run():
        run_training(
            difficulty=difficulty.strip().lower(),
            phase=phase.strip().lower() if phase else "max_score",
            timesteps=max(5000, min(1_000_000, timesteps)),
            progress=_train_progress,
            stop_event=_train_stop_event,
        )

    _train_thread = threading.Thread(target=run, daemon=True)
    _train_thread.start()
    return {"ok": True, "difficulty": difficulty, "phase": phase, "timesteps": timesteps}


@app.post("/api/train/stop")
def train_stop():
    """Stopp pågående trening."""
    global _train_stop_event
    if _train_stop_event is not None:
        _train_stop_event.set()
    return {"ok": True}


@app.post("/api/train/night/start")
def train_night_start(
    difficulty: str = "medium",
    chunk_steps: int = 20_000,
):
    """Start kontinuerlig natt-trening (mock-stil) som kjører til den stoppes."""
    global _train_thread, _train_stop_event
    if _train_thread is not None and _train_thread.is_alive():
        return {"ok": False, "error": "Trening kjører allerede"}
    _train_stop_event = threading.Event()
    _train_stop_event.clear()

    from replika.packages.rl.train_runner import run_training_continuous

    def run():
        run_training_continuous(
            difficulty=difficulty.strip().lower(),
            progress=_train_progress,
            stop_event=_train_stop_event,
            chunk_steps=max(5000, min(200_000, chunk_steps)),
        )

    _train_thread = threading.Thread(target=run, daemon=True)
    _train_thread.start()
    return {"ok": True, "difficulty": difficulty, "mode": "night_continuous"}


@app.post("/api/train/night/stop")
def train_night_stop():
    """Stopp natt-trening."""
    return train_stop()


@app.post("/api/train/promote-best")
def train_promote_best(
    difficulty: str = "medium",
    score: int | None = None,
):
    """
    Promoter en score til best-score, typisk fra treningshistorikk i UI.
    Hvis score ikke oppgis brukes maks score fra _train_progress.history.
    """
    chosen = score
    if chosen is None:
        hist = _train_progress.get("history") or []
        if hist:
            chosen = max(int(h.get("score", -1)) for h in hist)
    if chosen is None or chosen < 0:
        return {"ok": False, "error": "Fant ingen gyldig score å promotere"}
    prev = get_best_score(difficulty)
    updated = set_best_score(difficulty, int(chosen), source="promoted_from_history")
    if updated:
        from replika.packages.shared.store import set_best_policy_kind
        set_best_policy_kind(difficulty, "rl")
    return {"ok": True, "updated": updated, "prev_best": prev, "best_score": get_best_score(difficulty)}


@app.post("/api/map")
def api_update_map(
    difficulty: str,
    item_positions: list[list[Any]],
    order_sequence: list[list[str]],
    grid_width: int | None = None,
    grid_height: int | None = None,
):
    """
    Mottar ekte data fra API og lagrer på riktig map for difficulty.
    Én oppdatering per dag (nullstilles 00:00). Returnerer map_updated_at.
    """
    from replika.packages.shared.constants import DIFFICULTIES
    spec = DIFFICULTIES.get(difficulty, DIFFICULTIES["medium"])
    w = grid_width or spec["grid"][0]
    h = grid_height or spec["grid"][1]
    positions = [((int(p[0]), int(p[1])), str(p[2])) for p in item_positions]
    date_iso = save_map_from_api(difficulty, positions, order_sequence, w, h)
    return {"map_updated_at": date_iso, "difficulty": difficulty}


@app.post("/game/start")
def start_game(
    difficulty: str = "medium",
    seed: int = 42,
    scenario_path: str | None = None,
    item_positions: list[list[Any]] | None = None,
    order_sequence: list[list[str]] | None = None,
):
    """Start et nytt spill. Bruker API-kart for difficulty hvis tilgjengelig, ellers seb-nivå."""
    positions_tuples = None
    if item_positions:
        positions_tuples = [((int(p[0]), int(p[1])), str(p[2])) for p in item_positions]
    fallback = Path(scenario_path) if scenario_path else _fallback_scenario_path(difficulty)
    scenario_dict = load_scenario_for_difficulty(difficulty, fallback_scenario_path=fallback)
    engine = GroceryEngine(
        difficulty=difficulty,
        seed=seed,
        scenario_path=fallback,
        item_positions=positions_tuples,
        order_sequence=order_sequence,
    )
    if scenario_dict is not None:
        engine.reset(scenario_dict=scenario_dict)
    else:
        engine.reset()
    out = engine.serialize_state()
    out["map_updated_at"] = get_map_updated_at(difficulty)
    out["best_score"] = get_best_score(difficulty)
    return {"state": out}


def _serialize_state_with_meta(engine: GroceryEngine, difficulty: str) -> dict[str, Any]:
    out = engine.serialize_state()
    out["map_updated_at"] = get_map_updated_at(difficulty)
    out["best_score"] = get_best_score(difficulty)
    return out


def _adjacent_item_id(state: Any, bot_id: int) -> str | None:
    """Returner item_id for en vare ved siden av boten (manhattan 1)."""
    bot = next((b for b in state.bots if b.id == bot_id), None)
    if not bot:
        return None
    x, y = bot.position[0], bot.position[1]
    adjacent = {(x + dx, y + dy) for dx, dy in [(0, -1), (0, 1), (-1, 0), (1, 0)]}
    for i in state.items:
        if (i.position[0], i.position[1]) in adjacent:
            return i.id
    return None


def _apply_override(state: Any, actions: list[dict], override: dict) -> None:
    """Overskriv action for én bot (muterer actions). Ved pick_up fylles item_id."""
    bot_id = override.get("bot", 0)
    if isinstance(bot_id, str):
        bot_id = int(bot_id)
    action = override.get("action", "wait")
    for a in actions:
        a_bot = a.get("bot")
        if a_bot is not None and int(a_bot) == int(bot_id):
            a["action"] = action
            if action == "pick_up":
                item_id = _adjacent_item_id(state, bot_id)
                if item_id:
                    a["item_id"] = item_id
            break


def _build_mock_order_stream(difficulty: str, seed: int, count: int = 60) -> list[list[str]]:
    """Lag en variert ordre-kø for mock-modus (minst 50)."""
    import random
    spec = DIFFICULTIES.get(difficulty, DIFFICULTIES["medium"])
    pool = ITEM_POOL[: spec["item_types"]]
    lo, hi = spec["order_size"]
    rng = random.Random(seed)
    out: list[list[str]] = []
    for i in range(max(50, count)):
        n = rng.randint(lo, hi)
        # Tving inn variasjon med roterende item som første vare
        first = pool[i % len(pool)] if pool else "milk"
        rest = [rng.choice(pool) for _ in range(max(0, n - 1))] if pool else []
        order = [first] + rest
        out.append(order)
    return out


@app.websocket("/ws")
async def game_ws(websocket: WebSocket):
    await websocket.accept()
    difficulty = "medium"
    seed = 42
    mode = "real"
    raw_query = websocket.scope.get("query_string") or b""
    query = raw_query.decode("utf-8") if isinstance(raw_query, bytes) else raw_query
    for k, v in parse_qsl(query, keep_blank_values=True):
        if k == "difficulty":
            difficulty = v.strip()
        elif k == "seed":
            try:
                seed = int(v)
            except ValueError:
                pass
        elif k == "mode":
            mode = (v or "real").strip().lower()

    if mode == "mock" and "seed=" not in query:
        # Nytt tilfeldig mock-kart per kjøring (for nattmodus/autorestart)
        seed = int(time.time() * 1000) % 1_000_000_000

    scenario_dict = None
    if mode == "real":
        scenario_dict = load_scenario_for_difficulty(difficulty, fallback_scenario_path=_fallback_scenario_path(difficulty))
    mock_orders = _build_mock_order_stream(difficulty, seed, count=80) if mode == "mock" else None
    engine = GroceryEngine(difficulty=difficulty, seed=seed, order_sequence=mock_orders)
    if scenario_dict is not None:
        engine.reset(scenario_dict=scenario_dict)
    else:
        engine.reset()

    reservations: dict[str, int] = {}
    await websocket.send_json(_serialize_state_with_meta(engine, difficulty))

    try:
        while True:
            raw = await websocket.receive_text()
            payload = json.loads(raw)

            if payload.get("save_run_as_best"):
                score = payload.get("score", 0)
                replay = payload.get("replay", [])
                updated = set_best_score(difficulty, score, source="human_run")
                replay_dir = REPLIKA_ROOT / "data" / "replays"
                replay_dir.mkdir(parents=True, exist_ok=True)
                from datetime import datetime
                path = replay_dir / f"{difficulty}_human_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
                with open(path, "w", encoding="utf-8") as f:
                    json.dump({"score": score, "replay": replay}, f, indent=0)
                await websocket.send_json({
                    "type": "saved_run",
                    "score": score,
                    "best_score": get_best_score(difficulty),
                    "best_updated": updated,
                    "replay_path": str(path),
                })
                continue

            use_baseline = payload.get("use_baseline") or payload.get("get_actions")
            override = payload.get("override")
            manual_only = bool(payload.get("manual_only"))

            if use_baseline or override:
                state = engine.state
                if state is not None:
                    if manual_only:
                        actions = [{"bot": b.id, "action": "wait"} for b in state.bots]
                    else:
                        actions = get_best_bot_actions(state, difficulty, reservations)
                    if override:
                        _apply_override(state, actions, override)
                    next_state, info, done = engine.step(actions)
                else:
                    next_state, info, done = engine.state, {}, False
            else:
                actions = parse_actions(payload)
                next_state, info, done = engine.step(actions)

            if done:
                score = next_state.score
                updated = set_best_score(difficulty, score, source="live")
                await websocket.send_json({
                    "type": "game_over",
                    "score": score,
                    "round": next_state.round,
                    "best_score": get_best_score(difficulty),
                    "best_updated": updated,
                })
                break
            await websocket.send_json(_serialize_state_with_meta(engine, difficulty))
    except WebSocketDisconnect:
        return


@app.websocket("/ws-proxy")
async def game_ws_proxy(websocket: WebSocket):
    """
    Proxy mot ekte API (f.eks. game.ainm.no): browser sender target_url,
    Replika kobler til ainm, kjører vår beste bot og sender actions tilbake.
    Slik kan du spille med trent bot mot ekte server og hente mer data.
    """
    await websocket.accept()
    target_url = None
    try:
        raw = await asyncio.wait_for(websocket.receive_text(), timeout=30.0)
        payload = json.loads(raw)
        target_url = payload.get("target_url") or payload.get("url") or ""
        if not target_url.startswith("wss://") and not target_url.startswith("ws://"):
            await websocket.send_json({"error": "target_url må være wss:// eller ws://"})
            return
    except asyncio.TimeoutError:
        await websocket.send_json({"error": "Timeout: send target_url innen 30 s"})
        return
    except Exception as e:
        await websocket.send_json({"error": str(e)})
        return

    difficulty = "medium"
    reservations = {}
    try:
        async with websockets.connect(target_url) as external:
            while True:
                msg = await external.recv()
                data = json.loads(msg) if isinstance(msg, str) else json.loads(msg.decode("utf-8"))
                if data.get("type") == "game_over" or data.get("game_over"):
                    await websocket.send_json(data)
                    break
                try:
                    state = dict_to_game_state(data)
                    actions = get_best_bot_actions(state, difficulty, reservations)
                    await external.send(json.dumps({"actions": actions}))
                except Exception:
                    await external.send(json.dumps({"actions": []}))
                await websocket.send_json(data)
    except websockets.exceptions.ConnectionClosed:
        await websocket.send_json({"type": "game_over", "error": "Kobling til ekte API lukket"})
    except Exception as e:
        await websocket.send_json({"type": "game_over", "error": str(e)})
