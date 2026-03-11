# Nightmare-modus optimalisering mot 1000 poeng

## Testresultat (før endringer)

- **Score:** 24 poeng
- **Varer levert:** 14
- **Ordrer fullført:** 2
- **Runder:** 500
- **Kritisk observasjon:** Score lå fast på 24 fra runde ~310 til 500 (~190 runder uten fremgang)

## Hovedårsak: Drop-off deadlock

**Problem:** Bots med fullt inventar av *ubrukelige* varer (f.eks. melk×3) sto på drop-off-sonene og utførte `drop_off` hver runde. De leverte ingenting (kun matchende varer leveres) men blokkerte de 3 drop-off-cellene.

Bots med *nyttige* varer (cheese, rice, eggs, bread) kunne ikke nå drop-off fordi sonene var okkupert.

**Årsak:** Logikken `others_waiting` krevde `would_complete_order` – altså at én bot alene kunne fullføre hele ordren. I Nightmare trengs 4–6 varetyper per ordre, så ingen enkelt bot kan levere alt. Derfor ble `others_waiting` alltid `False`, og bots med ubrukelige varer flyttet seg aldri.

## Implementerte endringer

### 1. Flytt vekk fra drop-off når andre har nyttige varer

**Fil:** `bot.py` linje ~456–474

- **Før:** Flytt vekk kun hvis `would_complete_order(b, needed)` for en annen bot.
- **Etter:** Flytt vekk hvis *noen* annen bot har nyttige varer (`get_useful_inventory_items > 0`).

### 2. Ikke gå tilbake til drop-off når andre har nyttige varer

**Fil:** `bot.py` linje ~699–710

- **Før:** Bots med fullt ubrukelig inventar navigerte alltid til drop-off (for å være klar ved ordreskifte).
- **Etter:** Naviger ikke til drop-off hvis andre bots har nyttige varer – unngår å blokkere dem.

### 3. Raskere oppstartsspredning

**Fil:** `bot.py` linje ~707–715

- Økt spredningsfase fra 15 til 25 runder.
- Hver bot får unik førstvalg-retning (`bot_id % 4`) for raskere spredning fra spawn.

## Hva som kreves for 1000 poeng

**Poengberegning:** +1 per vare levert, +5 per fullført ordre.

For 1000 poeng (eksempel):
- 800 varer + 40 ordrer = 800 + 200 = 1000
- Eller 700 varer + 60 ordrer = 700 + 300 = 1000

**Nightmare-spesifikasjon:**
- 500 runder
- 20 bots
- 3 drop-off-soner
- 21 varetyper, 4–6 varer per ordre

**Teoretisk maks:** Med 20 bots og effektiv koordinering kan man i beste fall levere ~2–3 varer per runde → 1000–1500 varer på 500 runder. 1000 poeng er mulig med god strategi.

## Videre forbedringsforslag

### Prioritet 1: Test med ny token
Tokenet du brukte er utløpt. Hent nytt token fra [dev.ainm.no/challenge](https://dev.ainm.no/challenge) og kjør:
```bash
python3 bot.py "wss://game.ainm.no/ws?token=NYTT_TOKEN"
```

### Prioritet 2: Stuck-terskel
I `TILBAKEMELDING-flaskehalser.md` anbefales stuck-terskel 3. Nå brukes 2 for Nightmare. Ved vedvarende problemer: prøv 1 for order-completing bots.

### Prioritet 3: Scarcity-bonus
I `score_item` (strategy.py) finnes allerede scarcity-bonus. Sjekk at `scarcity_threshold=5` for Nightmare brukes konsekvent.

### Prioritet 4: Imitation/MAPPO-modeller
Boten prøver `imitation_policy` og `mappo_policy` for 20 bots. Kjør med modell for mulig bedre ytelse:
```bash
python3 bot.py "wss://..." --imitation models/imitation.pt
# eller
python3 bot.py "wss://..." --mappo models/mappo_ep1000.pt
```

### Prioritet 5: Zone-tildeling for 3 drop-off-soner
`assign_items_globally` bruker `bot_id % 3` for å fordele collectors på soner. Verifiser at dette matcher kartets layout.

## Oppsummering

Hovedproblemet var drop-off-deadlock: bots med ubrukelige varer blokkerte sonene. Med de nye endringene skal de flytte seg når andre har nyttige varer, og unngå å gå tilbake og blokkere på nytt.

Test med nytt token for å bekrefte forbedringen.
