# Replika – Grocery Bot-klone med RL

Egen klone av Grocery Bot med samme gameplay-loop, WebSocket-protokoll, simulator og RL-treningsmiljø.

**Sømløs integrasjon:** Beste bot (easy/medium/…) oppdateres automatisk ved bedre resultat i ekte API-runder eller lokaltrening. Samme beste gjelder alle maps. Kart fra ekte API lagres på riktig difficulty og brukes automatisk; «Map oppdatert» vises i UI (én oppdatering per dag, nullstilles 00:00).

## Struktur

```
replika/
  packages/
    shared/       protocol, types, constants
    engine/       state, rules, pathfinding, generator, simulator, baseline_bot
    rl/           Gymnasium env, rewards, train_ppo
  apps/
    api/          FastAPI + WebSocket server
  data/
    maps/         scenario JSON (eller bruk ../seb/data/cache/scenarios/)
    replays/      replay-eksport
```

## Koordinater for varer og bestillingsrekkefølge

- **Fra nivå-filer:** Last scenario fra `seb/data/cache/scenarios/medium_latest.json` (eller `data/maps/`) – inneholder `items` (id, type, position) og `initial_orders` / `order_stream`.
- **Fra ekte API:** Bruk engine med:
  - `item_positions=[((x,y), "milk"), ...]` – koordinater for varer
  - `order_sequence=[["milk","bread"], ["eggs"], ...]` – bestillings rekkefølge

Eksempel:

```python
from replika.packages.engine.simulator import GroceryEngine

engine = GroceryEngine(
    difficulty="medium",
    seed=42,
    item_positions=[((5, 5), "milk"), ((7, 7), "bread")],
    order_sequence=[["milk", "bread"], ["eggs"]],
)
state = engine.reset()
```

REST: `POST /game/start?difficulty=medium&seed=42` med body:

```json
{
  "item_positions": [[5, 5, "milk"], [7, 7, "bread"]],
  "order_sequence": [["milk", "bread"], ["eggs"]]
}
```

## Kjøre server

```bash
cd replika
pip install -r requirements.txt
# Fra repo-root slik at replika-pakken finnes:
cd ..
python -m uvicorn replika.apps.api.main:app --reload --host 0.0.0.0 --port 8001
```

WebSocket: `ws://localhost:8001/ws` – mottar `game_state`, sender `{"actions": [{"bot": 0, "action": "move_up"}]}`.

## Kjøre med nivå fra seb

```python
from pathlib import Path
from replika.packages.engine.simulator import GroceryEngine

scenario = Path("seb/data/cache/scenarios/medium_latest.json")
engine = GroceryEngine(difficulty="medium", seed=42, scenario_path=scenario)
state = engine.reset()
```

## RL – trene boten på de to første bestillingene

Boten trenes på å fullføre **begge** ordre (active + preview) best mulig. Miljøet gir bonus når begge er levert og avslutter episoden da.

**1. Installer RL-avhengigheter (én gang):**
```bash
pip install gymnasium stable-baselines3
```

**2. Kjør trening (fra repo-root `nm i ai`):**
```bash
# Medium (3 bots) – anbefalt for å matche ekte API
python -m replika.packages.rl.train_ppo medium

# Flere steg (valgfritt)
python -m replika.packages.rl.train_ppo medium --timesteps 500000

# Easy (1 bot) for raskere eksperimenter
python -m replika.packages.rl.train_ppo easy
```

Etter trening lagres beste modell i `replika/data/best_bots/medium/` (eller valgt difficulty). Den brukes automatisk når du spiller lokalt eller via proxy mot ekte API.

### Tren bot fra nettsiden (localhost)

Åpne `replika/apps/web/index.html` og bruk panelet **«Tren bot»**. Der kan du:

- Velge **difficulty** og **timesteps**
- **Fase 1 – Maks poeng først:** Boten trenes på å nå maks score (alle varer levert + 5 per bestilling; 2 ordre → +10). Progresjon vises live: steg, siste episode-score, maks score for episoden.
- **Fase 2 – Færrest steg:** Samme poeng, men med liten straff per steg slik at boten lærer å fullføre på færrest mulig trekk (nyttig når neste bestilling kommer fra ekte API).

**Maks score** per episode = antall varer i de to ordrene + 5×2 (to fullførte bestillinger). UI viser «Maks score (episode)» og «Siste episode: score X, steg Y» så du ser om treningen nærmer seg målet.

**Observasjonsfase og kart:** De første 5 steg i hver episode gir 0 reward slik at boten kan «se kartet» uten press. Observasjonen inkluderer også normaliserte koordinater for opptil 3 varer som trengs i active order, slik at boten får eksplisitt informasjon om hvor den skal hente – og belønning for å plukke riktig vare (+0,8) og levere (+1, +5).

## Bruke trent bot mot ekte API (game.ainm.no)

1. Start Replika-server: `python -m uvicorn replika.apps.api.main:app --host 0.0.0.0 --port 8001`
2. Åpne `replika/apps/web/index.html` i nettleser.
3. Lim inn **hele WS-URL med token** i feltet «Custom WS-URL (ekte API)», f.eks.  
   `wss://game.ainm.no/ws?token=...`
4. Klikk **Koble til WS**.

Da kobler UI til Replika sin **proxy** (`/ws-proxy`). Replika kobler til ainm.no med tokenet, mottar state, kjører **vår beste bot** (baseline eller RL) og sender actions tilbake til ainm. Du ser spillet i sanntid; når tokenet utløper, lim inn nytt token og koble til på nytt.

Slik får du mer data fra ekte API og kan trene videre (f.eks. med data fra ainm som kart/ordre).

## Gjenbruke modell neste dag (nye varer/bestillinger)

Plassering av varer og bestillingsrekkefølge endres hver dag. Du trenger **ikke** å trene fra scratch:

- **Samme modell:** Policyen har lært *oppførsel* (gå mot vare → plukk → gå til drop → lever). Det generaliserer til nye kart: observasjonen er rutenett + varer/ordrer, så modellen kan ofte takle ny layout med **null** ekstra trening – bare kjør med dagens kart.
- **Videre trening (anbefalt):** Last inn gårsdagens modell og kjør **videre trening** (færre timesteps, f.eks. 20k–50k) på dagens scenario. Da tilpasser boten seg raskt til nye posisjoner og ordre uten å glemme det den allerede kan.
- **Praktisk:** Behold `data/best_bots/<difficulty>/model.zip`. Neste dag: start trening med samme difficulty – `train_ppo.py` kan utvides til å laste eksisterende modell og kalle `model.learn()` videre i stedet for å lage ny modell. Da gjenbruker du både modell og tid.

## Baseline-bot

```python
from replika.packages.engine.baseline_bot import choose_baseline_actions
from replika.packages.engine.simulator import GroceryEngine

engine = GroceryEngine(difficulty="medium", seed=42)
state = engine.reset()
reservations = {}
actions = choose_baseline_actions(state, reservations)
state, info, done = engine.step(actions)
```

## Beste bot og kart

- **Beste bot:** Lagres i `data/best_bots/<difficulty>/` (metadata.json + evt. model.zip). Oppdateres automatisk når du får bedre score i WebSocket-spill eller ved lokaltrening/PPO. API og UI bruker alltid denne.
- **Hvor havner beste score etter trening?** I `data/best_bots/<difficulty>/metadata.json` som `score`. Trening via UI/API oppdaterer dette automatisk ved bedre eval-score, og live-spill oppdaterer også ved bedre faktisk runde-score.
- **Kart fra API:** `POST /api/map` med `difficulty`, `item_positions`, `order_sequence` lagrer i `data/maps_from_api/<difficulty>_<YYYY-MM-DD>.json`. Én fil per dag; samme dag overskrives ikke. Ved spillstart lastes dagens kart for den difficulty hvis det finnes.
- **Map oppdatert:** UI viser «Map oppdatert: YYYY-MM-DD» fra `state.map_updated_at`.

## Mock vs ekte data

- **Ekte data:** Bruk lagret API-kart for dagen (hvis finnes), ellers fallback.
- **Mock data:** Genererer nytt tilfeldig scenario (seed) ved ny kjøring. Praktisk for nattkjøring.
- **Nattmodus (mock):** I UI auto-restarter spillet når runden slutter (300), og beste score oppdateres automatisk når en bedre runde oppnås.
- **Nattmodus (mock) nå:** Kontinuerlig RL-trening i bakgrunnen (start/stopp fra UI). Mock bruker variert ordre-kø (>= 50 ordre) og oppdaterer beste modell/score periodisk ved forbedring.

## Milepæler

1. Engine med reset/step, fixed map, 1 bot
2. Full WebSocket-loop, multi-bot, order pipeline, replay export
3. Heuristisk baseline, reservation system
4. Gym-wrapper, PPO på easy, eval
5. Hybrid RL/planner, curriculum, større kart
