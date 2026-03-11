# Hva er galt nå – hvordan skaffe mer poeng?

## Nåværende status (etter drop-off-fix)

- **Score:** 69 (opp fra 24)
- **Varer:** 39, **Ordrer:** 6
- **Flaskehals:** Score stoppet på 69 fra runde ~450; ordren manglet `eggs: 1` i ~40 runder

---

## 1. Siste-vare-flaskehals (eggs: 1)

**Problem:** Når ordren mangler bare én varetype, kan vi henge i mange runder.

**Mulige årsaker:**
- **A)** En stuck-bot har egg i inventar, men når ikke drop-off (blokkert i korridorer)
- **B)** Egg finnes på kartet, men ingen ledig bot når dem (alle har fullt inventar eller er i feil sone)
- **C)** Egg er svært sjeldne på kartet (1–2 stk) og langt unna

**Tiltak:**
- **Stuck-bots med nyttige varer:** Mer aggressiv stuck-escape – bruk `ignore_occupied` tidligere for bots som har siste manglende vare
- **Backup-henting:** Ved 1 type igjen, la 2 bots targete samme type (allerede delvis implementert når `count_on_map <= 2`)
- **Scarcity:** Øk bonus for sjeldne varer når `len(needed_items) == 1`

---

## 2. For mange stuck-bots (10–12 av 20)

**Problem:** 50–60 % av bots er markert som stuck med fullt inventar av ubrukelige varer. De blokkerer korridorer og reduserer antall aktive collectors.

**Årsak:** Bots med fullt ubrukelig inventar:
- Skal ikke gå til drop-off når andre har nyttige varer
- Havner i zone center / random walk
- Oscillerer eller blokkerer hverandre i trange ganger

**Tiltak:**
- **Parkering:** La bots med ubrukelig inventar navigere mot kartkanter eller mindre trafikkerte områder i stedet for tilfeldig bevegelse
- **Raskere dump:** Når ingen har nyttige varer, la dem gå til drop-off og tømme (ordre kan skifte)
- **Oscillasjonsdeteksjon:** Vurder om 2-celler-oscillasjon er for streng – kan gi falske stuck i trange ganger

---

## 3. Tomt inventar på drop-off (Bot 1-bug)

**Problem:** Bot med tomt inventar på drop-off utfører `drop_off` i stedet for å flytte seg. Det blokkerer sonen for collectors.

**Årsak:** Blokken `at_dropoff and not useful_now` gjelder også tomt inventar. Når `others_with_useful` er false, returneres `drop_off` – men med tomt inventar er det meningsløst.

**Tiltak:** Legg til `len(inventory) > 0` i betingelsen, eller håndter tomt inventar eksplisitt: alltid prøv å flytte vekk for å frigjøre plass.

---

## 4. Korridor-køer og pathfinding

**Problem:** Med mange bots i trange ganger kan pathfinding feile fordi `occupied` er for streng. Bots med nyttige varer venter i kø.

**Tiltak:**
- Bruk `ignore_occupied` tidligere for bots som har ordre-fullførende varer
- Vurder å prioritere nærmeste drop-off sterkere enn zone-tildeling når det er 1–2 varer igjen

---

## 5. Global assignment vs. zone

**Problem:** `assign_items_globally` ekskluderer stuck-bots. Med 12 stuck får bare 8 bots oppgaver. Stuck-bots med fullt ubrukelig inventar kan ikke samle nye varer før de har dumpet.

**Tiltak:** Sørg for at bots med ubrukelig inventar faktisk når drop-off og tømmer når det er trygt (ingen andre med nyttige varer).

---

## 6. Oppstart (rounds 0–20)

**Problem:** Bot 1 gjorde `drop_off` med tomt inventar i de første rundene – mulig fordi spawn [28,16] er på eller ved en drop-off-sone.

**Tiltak:** Sjekk at bots med tomt inventar aldri gjør `drop_off`; de skal spres eller samle.

---

## Prioriterte endringer

| Prioritet | Tiltak | Forventet effekt |
|----------|--------|------------------|
| 1 | Fiks tom-inventar-på-drop-off: alltid flytt vekk | Frigjør soner for collectors |
| 2 | Mer aggressiv stuck-escape for bots med siste vare | Færre ordrer som henger på 1 type |
| 3 | Ved 1 type igjen: øk scarcity-bonus for den typen | Raskere henting av siste vare |
| 4 | Bots med ubrukelig inventar: naviger til drop-off når ingen har nyttige varer | Færre stuck-bots, mer kapasitet |
| 5 | Parkering for ubrukelige bots: naviger mot kanter | Mindre blokkering i korridorer |

---

## Teoretisk potensiale

Med 500 runder og 20 bots:
- Maks ~2–3 varer/runde ved god koordinering → 1000–1500 varer
- 1000 poeng ≈ 800 varer + 40 ordrer

For å nærme oss dette trengs:
- Færre stuck-bots
- Raskere fullføring av ordrer som mangler 1 type
- Mindre blokkering ved drop-off
