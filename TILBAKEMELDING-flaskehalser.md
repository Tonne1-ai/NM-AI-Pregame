# Tilbakemelding: Hvordan øke poeng og antall fullførte ordrer

## Nåværende resultat (referanse)
- **Score 109**, 59 items delivered, **10 orders completed** på 500 runder.
- Efficiency ~0,21 items/round mot slutten.
- Teoretisk maks: 500 runder × 0,21 ≈ 105 leveranser; med 4–6 varer per ordre og +5 per fullført ordre er det rom for flere fullførte ordrer hvis vi reduserer «dødtid».

---

## Hvor det stopper opp / hvorfor færre ordrer fullføres

### 1. **Siste varetype mangler lenge (1-type-flaskehals)**
- Når ordren mangler bare **én** varetype (f.eks. `cream: 1`), er det kun én bot som kan levere den (den som har den) eller én som må hente den.
- Hvis den boten er **treg** (lang vei til drop-off eller blokkert), teller vi den som «in transit» og sender **ikke** en ekstra bot for å hente samme type (for å unngå overhenting). Det er riktig, men hvis den boten er **stuck** (har ikke flyttet seg på 5 runder), ekskluderer vi den fra in-transit og en annen bot kan hente. **5 runder** kan være mange: vi «venter» opptil 5 runder før vi sender backup.
- **Forslag:** Senk stuck-terskel fra **5 til 3** runder. Da regner vi raskere en bot som stuck og lar andre hente den siste varetypen, så flere ordrer fullføres. Risiko: noen ganger to bots henter samme type (én leverer, én har «ekstra»); akseptabelt for å maksimere orders completed.

### 2. **Order completion-bonus bruker ikke «sjeldenhet»**
- `score_item` gir stor bonus (5000) for «denne plukken fullfører ordren» og 2000 for «bare én type gjenstår etterpå».
- Vi vurderer **ikke** om denne varetypen finnes på få hyller. Hvis det bare finnes **én** cream på kartet og ordren mangler cream, bør den få ekstra høy prioritet slik at nærmeste ledige bot går dit fort.
- **Forslag:** I `find_best_item_in_zone` / `score_item`: legg inn en **scarcity-bonus**. Tell antall items per type på kartet; hvis `item_type` trengs og det finnes færre forekomster enn antall bots som kan spare å gå etter den (f.eks. ≤ 2), gi ekstra poeng (f.eks. +500 eller +1000). Da prioriteres «sjelden» varetype høyere og siste vare kommer raskere til drop-off.

### 3. **Oppstart: alle 20 bots starter på samme celle**
- De første 20–30 rundene brukes på å spre bots (move_up/move_left osv.). Ingen plukker eller leverer.
- **Forslag:** Mindre å gjøre i logikk her; kun mulig å spre raskere (f.eks. ulike retninger per bot fra runde 0). Kan gi noen ekstra runder med leveranser.

### 4. **Fullt inventar med ubrukelige varer**
- Bot med 3 varer som ikke matcher aktiv ordre går til drop-off og spammer `drop_off`. Det er allerede implementert og bra.
- Hvis den boten er **langt** unna drop-off, brukes mange runder på å gå. Samtidig kan **ingen andre** plukke den siste nødvendige varetypen fordi vi tror «noen har den» (den som er full av ubrukelige varer har kanskje én nyttig som vi teller som in-transit). Sjekk: vi bruker `needed` fra server og in_transit fra **alle** bots (unntatt stuck). Så en bot med [useless, useless, cream] telles som «cream in transit». Den går mot drop-off; når den leverer, er ordren fullført. Problemet er bare at den kan ta lang tid. **Nearest-dropoff-fiksen** hjelper allerede her. Ingen ekstra endring nødvendig for denne spesifikke situasjonen.

### 5. **Prioritere levering som fullfører ordren**
- Når én bot har **siste** manglende vare og går til drop-off, vil ordren fullføres når den når fram. Vi prioriterer allerede alle med nyttige varer til å levere og bruker nærmeste drop-off. Vi sorterer ikke eksplisitt «den som fullfører ordren går først».
- **Forslag (valgfritt):** I `decide_actions`, sorter bots slik at bots hvis levering **ville fullføre** aktiv ordre (remaining_needs etter deres inventory = 0) kommer først. Da får de pathfinding før andre og kan ofte fullføre ordren én runde raskere.

---

## Anbefalt rekkefølge for å øke «orders completed»

| Prioritet | Tiltak | Effekt |
|-----------|--------|--------|
| 1 | **Senk stuck-terskel** fra 5 til 3 runder i `bot.py` | Raskere backup når bot med siste vare henger; færre ordrer som sitter på «mangler 1 type» i mange runder. |
| 2 | **Scarcity-bonus** i `score_item` / `find_best_item_in_zone`: øk poeng for varetyper som finnes få ganger på kartet og trengs for aktiv ordre. | Siste, sjeldne vare hentes raskere; flere ordrer fullføres. |
| 3 | (Valgfritt) **Sorter bots** slik at «leverer og fullfører ordre» går først. | Kan spare 1–2 runder per ordre. |

---

## Kort oppsummert
- **Hvor det stopper opp:** (a) venter på én bot som har siste vare (stuck eller treg), (b) siste varetype er «sjelden» og prioriteres ikke nok, (c) noe dødtid i oppstart.
- **Hvorfor færre ordrer fullføres:** Hver ordre krever 4–6 varer; hvis én type trengs lenge (én bot har den men når ikke drop-off, eller ingen henter den fordi vi tror noen har den), fullføres ikke ordren før runder er brukt opp. Stuck-logikk og scarcity-prioritering vil hjelpe mest.
- **Konkrete steg:** Implementer stuck 3 runder og scarcity-bonus først; mål er flere «orders completed» og høyere total score.
