# Grocery Bot – Visualisering

En visuell guide til hva som skjer i koden, slik at du kan optimalisere.

---

## 1. Overordnet arkitektur

```
┌─────────────────────────────────────────────────────────────────────────┐
│                         NM i AI Grocery Bot                              │
├─────────────────────────────────────────────────────────────────────────┤
│                                                                          │
│   ┌─────────────┐         ┌──────────────────┐         ┌──────────────┐ │
│   │   bot.py    │ ──────► │   strategy.py    │ ──────► │ pathfinding  │ │
│   │             │         │                  │         │    .py       │ │
│   │ WebSocket   │         │ BotCoordinator   │         │              │ │
│   │ Game loop   │         │ ZoneManager     │         │ A* / BFS     │
│   │ decide_*    │         │ should_deliver   │         │ get_move_*   │ │
│   └──────┬──────┘         │ find_best_item   │         └──────────────┘ │
│          │                └──────────────────┘                          │
│          │                                                               │
└──────────┼───────────────────────────────────────────────────────────────┘
           │
           │  wss://
           ▼
┌─────────────────────────────────────────────────────────────────────────┐
│                    Game Server (game-dev.ainm.no)                         │
│  Sender game_state → Mottar actions → Oppdaterer spill → Neste runde     │
└─────────────────────────────────────────────────────────────────────────┘
```

---

## 2. Rundeflyt (hva skjer hver runde)

```mermaid
sequenceDiagram
    participant Server as Game Server
    participant Bot as bot.py
    participant Strategy as strategy.py
    participant Path as pathfinding.py

    Server->>Bot: game_state (round, bots, items, orders)
    Bot->>Bot: coordinator.reset_assignments()
    
    loop For hver bot
        Bot->>Strategy: should_deliver(bot, order)?
        alt Skal levere
            Bot->>Path: get_next_move(pos, drop_off)
            Path-->>Bot: move_up/down/left/right
        else Skal plukke
            Bot->>Strategy: find_best_item_in_zone(...)
            Strategy-->>Bot: target_item
            Bot->>Path: get_move_towards_adjacent(pos, item)
            Path-->>Bot: move eller pick_up
        end
    end
    
    Bot->>Server: actions: [{bot, action}, ...]
    Server->>Server: Utfør handlinger, neste runde
```

---

## 3. Beslutningstre for én bot

```mermaid
flowchart TD
    subgraph input [Input]
        A[Bot posisjon, inventory, ordrer]
    end
    
    A --> B{Har nyttige varer\nOG full inventory\nELLER ved drop-off?}
    
    B -->|Ja| C{Ved drop-off-sone?}
    C -->|Ja| D[action: drop_off]
    C -->|Nei| E[A* pathfinding til nærmeste drop-off]
    
    B -->|Nei| F{Inventory full\n3 varer?}
    F -->|Ja| G[Gå til drop-off for å tømme]
    
    F -->|Nei| H{Aktiv ordre\ntrenger varer?}
    H -->|Ja| I[find_best_item_in_zone]
    I --> J{Adjacent til\nvalgt vare?}
    J -->|Ja| K[action: pick_up]
    J -->|Nei| L[get_move_towards_adjacent]
    
    H -->|Nei| M{Preview-ordre\nnesten ferdig?}
    M -->|Ja| N[Plukk preview-varer]
    M -->|Nei| O[action: wait]
```

---

## 4. Sonefordeling (flere bots)

Kartet deles vertikalt. Hver bot prioriterer varer i sin sone.

```mermaid
flowchart LR
    subgraph Map [Kart sett ovenfra]
        subgraph Zone0 [Sone 0 - Bot 0]
            Z0[Varer her]
        end
        subgraph Zone1 [Sone 1 - Bot 1]
            Z1[Varer her]
        end
        subgraph Zone2 [Sone 2 - Bot 2]
            Z2[Varer her]
        end
    end
    
    B0[Bot 0] --> Zone0
    B1[Bot 1] --> Zone1
    B2[Bot 2] --> Zone2
```

```
┌─────────────────────────────────────────────────────┐
│  Sone 0   │  Sone 1   │  Sone 2   │  ...           │  ← width
│  Bot 0    │  Bot 1    │  Bot 2    │                 │
│  ░░░░░░░  │  ░░░░░░░  │  ░░░░░░░  │                 │
│  ░ H ░    │  ░ H ░    │  ░ H ░    │   H = hyller    │
│  ░░░░░░░  │  ░░░░░░░  │  ░░░░░░░  │   ░ = gang      │
│  ░░░░░░░  │  ░░░░░░░  │  ░░░░░░░  │                 │
└─────────────────────────────────────────────────────┘
         height
```

---

## 5. Koordinering – unngå at to bots tar samme vare

```mermaid
flowchart TD
    subgraph RoundStart [Rundestart]
        R[coordinator.reset_assignments]
    end
    
    subgraph BotA [Bot A sin tur]
        A1[Finn beste vare i sone]
        A2{Er vare i targeted_items?}
        A3[assign_item A, item_X]
        A4[Finn annen vare]
    end
    
    subgraph BotB [Bot B sin tur]
        B1[Finn beste vare i sone]
        B2{Er vare i targeted_items?}
        B3[assign_item B, item_Y]
        B4[Finn annen vare]
    end
    
    R --> A1 --> A2
    A2 -->|Nei| A3
    A2 -->|Ja| A4
    
    A3 --> B1 --> B2
    B2 -->|Nei| B3
    B2 -->|Ja| B4
```

**Data:**
- `bot_assignments`: { bot_id → item_id }
- `targeted_items`: { item_id, ... }

---

## 6. Varescoring (find_best_item_in_zone)

Hvordan en vare prioriteres:

```mermaid
flowchart LR
    subgraph Factors [Faktorer]
        F1[Aktiv ordre trenger?]
        F2[Preview ordre?]
        F3[Avstand til bot]
        F4[Avstand vare → drop-off]
    end
    
    subgraph Score [Score]
        S1["+1000/(dist+1) + 100×antall"]
        S2["+100/(dist+1)"]
        S3["-0.5 × dist til drop-off"]
    end
    
    F1 --> S1
    F2 --> S2
    F3 --> S1
    F4 --> S3
```

| Type            | Prioritet | Formel                          |
|-----------------|-----------|----------------------------------|
| Aktiv ordre     | Høyest    | 1000/(dist+1) + 100×antall       |
| Preview ordre   | Medium    | 100/(dist+1)                     |
| Langt fra drop-off | Straff | -0.5 × avstand                  |

---

## 7. Pathfinding – fra A til B

```mermaid
flowchart TD
    subgraph Scenario1 [Scenario: Levere til drop-off]
        A1[Bot på (3,5)]
        A2[Drop-off på (6,9)]
        A3[get_next_move_astar]
        A4[Returner: move_right eller move_down]
    end
    
    subgraph Scenario2 [Scenario: Plukke vare på hylle]
        B1[Bot på (2,4)]
        B2[Vare på hylle (4,4)]
        B3[find_adjacent_walkable]
        B4[Walkable: 3,4 og 5,4 og 4,3]
        B5[get_move_towards_adjacent]
        B6[A* til nærmeste adjacent]
    end
    
    A1 --> A2 --> A3 --> A4
    B1 --> B2 --> B3 --> B4 --> B5 --> B6
```

**Viktig:** Bots kan ikke gå på hyller. De må stå *ved siden av* (Manhattan distanse = 1) for å plukke opp.

---

## 8. Dataflyt – game_state → actions

```mermaid
flowchart TD
    subgraph In [Innkommende game_state]
        G1[round, max_rounds]
        G2[grid: width, height, walls]
        G3[bots: id, position, inventory]
        G4[items: id, type, position]
        G5[orders: items_required, items_delivered, status]
        G6[drop_off_zones]
    end
    
    subgraph Process [Prosessering]
        P1[update_map_data: walls, shelves, zones]
        P2[calculate_needed_items]
        P3[decide_bot_action per bot]
        P4[Pathfinding ved behov]
    end
    
    subgraph Out [Utgående actions]
        O1[{"bot": 0, "action": "move_right"}]
        O2[{"bot": 1, "action": "pick_up", "item_id": "..."}]
        O3[{"bot": 2, "action": "drop_off"}]
    end
    
    G1 --> P1
    G2 --> P1
    G3 --> P3
    G4 --> P3
    G5 --> P2 --> P3
    G6 --> P3
    
    P3 --> P4
    P4 --> O1
    P3 --> O2
    P3 --> O3
```

---

## 9. Handlingsoversikt

| Handling    | Når                          | Krav                          |
|------------|------------------------------|-------------------------------|
| `move_up`  | Navigere                     | Celle ikke blokkert           |
| `move_down`| Navigere                     | Celle ikke blokkert           |
| `move_left`| Navigere                     | Celle ikke blokkert           |
| `move_right`| Navigere                    | Celle ikke blokkert           |
| `pick_up`  | Plukke vare                  | Adjacent til hylle, inventory < 3 |
| `drop_off` | Levere varer                 | Står på drop-off-sone         |
| `wait`     | Ingen handling               | Alltid gyldig                 |

---

## 10. Fil → ansvar

| Fil           | Hovedansvar                                      |
|---------------|---------------------------------------------------|
| `bot.py`      | WebSocket, game loop, `decide_bot_action`, orkestrering |
| `strategy.py` | Koordinering, soner, scoring, `should_deliver`   |
| `pathfinding.py` | A*, navigasjon, adjacent-posisjoner           |

---

*Bruk denne oversikten når du optimaliserer. Fokus på `strategy.py` for logikk, `pathfinding.py` for navigasjon.*
