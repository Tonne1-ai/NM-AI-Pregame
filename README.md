# NM i AI - Grocery Bot 🤖🛒

Bot for NM i AI 2026 Grocery Bot Challenge - en oppvarmingsutfordring der du styrer bots i en dagligvarebutikk via WebSocket for å plukke opp varer og levere ordrer.

## Quick Start

### 1. Installer avhengigheter

```bash
pip3 install -r requirements.txt
```

Eller bruk setup-scriptet:
```bash
./setup.sh
```

### 2. Hent WebSocket-token

1. Gå til [dev.ainm.no/challenge](https://dev.ainm.no/challenge)
2. Logg inn med Google
3. Opprett eller bli med i et team
4. Velg en vanskelighetsgrad (start med **Easy**)
5. Klikk **"Play"** og kopier WebSocket-URL-en

### 3. Kjør boten

```bash
python3 bot.py "wss://game-dev.ainm.no/ws?token=YOUR_TOKEN_HERE"
```

## Prosjektstruktur

```
NM-AI-Pregame/
├── bot.py              # Hoved-WebSocket-klient og game loop
├── pathfinding.py      # BFS pathfinding rundt vegger/hyller
├── strategy.py         # Multi-bot koordinering og oppgavetildeling
├── requirements.txt    # Python-avhengigheter
├── README.md          # Denne filen
├── TESTING.md         # Testing og debugging guide
└── STRATEGY.md        # Strategi-guide og forbedringsforslag
```

## Hvordan det fungerer

Boten kobler til spill-serveren via WebSocket og:
1. Mottar game state hver runde (bot-posisjoner, varer, ordrer)
2. Beregner handlinger for alle bots
3. Sender handlinger tilbake til serveren
4. Gjentar i maks 300 runder

### Vanskelighetsgrader

| Nivå | Bots | Grid | Beskrivelse |
|------|------|------|-------------|
| Easy | 1 | 12×10 | Solo pathfinding |
| Medium | 3 | 16×12 | Team koordinering |
| Hard | 5 | 22×14 | Multi-agent planlegging |
| Expert | 10 | 28×18 | Massiv koordinering |
| Nightmare | 20 | 30×18 | Totalt kaos (3 drop-off zones) |

## Poengberegning

- **+1 poeng** per vare levert
- **+5 bonus** per fullført ordre
- **Leaderboard** = sum av beste scores på alle 5 maps

## Videre dokumentasjon

- [TESTING.md](TESTING.md) - Testing, debugging og vanlige problemer
- [STRATEGY.md](STRATEGY.md) - Forklaring av strategi og forbedringsforslag

## Rate Limits

- 60 sekunder cooldown mellom spill
- Maks 40 spill per time
- Maks 300 spill per dag per team

## Hovedkonkurransen

Dette er en oppvarmingsutfordring. Hovedkonkurransen går **19-22. mars 2026** med Computer Vision, NLP og Machine Learning-oppgaver.

Se [ainm.no](https://ainm.no) for mer info.
