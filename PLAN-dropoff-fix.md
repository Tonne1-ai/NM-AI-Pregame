# Plan: Fiks for «siste vare»-problem (score 16-stopp)

## Problem
- Bot med siste nødvendige vare (f.eks. eple) blir tilordnet en drop-off langt unna pga. congestion-scoring.
- Lang rute + pathfinding som unngår alle okkuperte celler → ofte ingen sti → fallback-sti som endrer seg hver runde → boten oscillerer og når aldri drop-off.
- Resultat: ordre fullføres ikke, score stopper (f.eks. på 16).

## Løsning (to endringer)

### 1. Begrens congestion slik at avstand vinner når den er stor

**Fil:** `bot.py` – `get_assigned_dropoff`

**Nå:** `score = dist + zone_congestion[i] * 10`  
Congestion kan gjøre at en sone 30 steg unna velges over en 4 steg unna.

**Endring:** Cap congestion-penalty slik at den ikke kan overstige en multipler av avstanden. Da vil nærmeste sone alltid vinne når den er tilstrekkelig mye nærmere.

```python
# Cap congestion penalty så avstand fortsatt teller
congestion_penalty = zone_congestion[i] * 10
congestion_cap = max(dist * 2, 15)  # minst 15 slik at nær full sone straffes
score = dist + min(congestion_penalty, congestion_cap)
```

**Alternativ (enklere):** Øk vekt på dist:  
`score = dist * 3 + zone_congestion[i] * 5`

---

### 2. Prøv nærmeste drop-off først ved navigasjon

**Fil:** `bot.py` – `_navigate_to_dropoff`

**Nå:** Rekkefølge er [assigned, deretter resten]. Assigned kan være langt unna.

**Endring:** Sorter alle drop-off-soner etter avstand fra `bot_pos` og prøv dem i den rekkefølgen (nærmest først). Både med og uten `occupied`.

```python
def _navigate_to_dropoff(self, bot_id: int, bot_pos: Tuple[int, int],
                         drop_off_zones: List[List[int]]) -> Optional[str]:
    # Sorter etter avstand fra bot – prøv nærmeste først
    targets = sorted(
        [tuple(dz) for dz in drop_off_zones],
        key=lambda z: abs(bot_pos[0] - z[0]) + abs(bot_pos[1] - z[1])
    )
    occupied = self.get_occupied_and_blocked(bot_id)
    for target in targets:
        move = get_next_move(bot_pos, target, self.walls, self.shelves, occupied,
                            self.width, self.height)
        if move:
            self.record_move_attempt(bot_id, bot_pos, move)
            return move
    for target in targets:
        move = get_next_move(bot_pos, target, self.walls, self.shelves, set(),
                            self.width, self.height)
        if move:
            self.record_move_attempt(bot_id, bot_pos, move)
            return move
    return None
```

---

## Oppsummering

| Steg | Fil      | Endring |
|------|----------|--------|
| 1    | `bot.py` | I `get_assigned_dropoff`: cap congestion med `min(congestion_penalty, max(dist*2, 15))` |
| 2    | `bot.py` | I `_navigate_to_dropoff`: bygg `targets` som drop-offs sortert på avstand fra `bot_pos` |

## Forventet effekt
- Bots med varer velger oftere nærmeste (eller nærmere) drop-off.
- Kortere sti → færre oscilleringer, flere leveranser, flere fullførte ordrer.

## Valgfri forbedring senere
- Hvis en bot har nyttige varer i mange runder uten å nå drop-off, kan vi for den boten midlertidig tvinge «kun nærmeste sone».
