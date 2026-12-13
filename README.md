# Tónatíð – Føroyska tónleikaspælið

Tónatíð er et **fysisk kortspil** med færøsk musik. Hvert kort har en QR-kode på forsiden og
kunstner, titel og udgivelsesår på bagsiden. Spillerne scanner QR-koden med telefonens almindelige
kamera, hører sangen og lægger kortet på sin plads i en tidslinje på bordet.

Hjemmesiden er kun et teknisk hjælpemiddel: den slår kortnummeret op og sender telefonen videre til
sangen på Spotify eller YouTube. Der er ingen digitale point, tidslinjer, konti eller servere. Har man
ikke kortene med, kan man trykke **Tak eitt kort** på forsiden og spille ved bordet med telefonen eller
computeren alene (afsnit 7).

| Del | Teknik |
|---|---|
| Sangdatabase | `songs.xlsx` (Excel) – den eneste datakilde |
| Hjemmeside | Statisk HTML, CSS og vanilla JavaScript i `docs/` → GitHub Pages |
| Data til hjemmesiden | `docs/data/songs.json` og `docs/data/answers.json` (genereres) |
| Værktøjer | Python, kun lokalt: id'er, validering, JSON, PDF-kort, statistik |

---

## Indhold

1. [Kom i gang (macOS)](#1-kom-i-gang-macos)
2. [Daglig brug – én kommando](#2-daglig-brug--én-kommando)
3. [Tilføj sange i Excel](#3-tilføj-sange-i-excel)
   - [Indsæt en hel liste på én gang](#indsæt-en-hel-liste-på-én-gang)
   - [Hent årstal og navne fra Spotify (valgfrit)](#hent-årstal-og-navne-fra-spotify-valgfrit)
4. [Permanente kortnumre](#4-permanente-kortnumre)
5. [Validering og statistik](#5-validering-og-statistik)
6. [JSON-databasen](#6-json-databasen)
7. [Hjemmesiden og lokal test](#7-hjemmesiden-og-lokal-test)
8. [Spillekort (PDF)](#8-spillekort-pdf)
9. [Dobbeltsidet print, skæring og laminering](#9-dobbeltsidet-print-skæring-og-laminering)
10. [Publicering på GitHub Pages](#10-publicering-på-github-pages)
11. [Ændr musiklinks uden at genprinte](#11-ændr-musiklinks-uden-at-genprinte)
12. [Konfiguration (config.json)](#12-konfiguration-configjson)
13. [Design og kortstørrelse](#13-design-og-kortstørrelse)
14. [Tests](#14-tests)
15. [Projektstruktur](#15-projektstruktur)
16. [Sikkerhed, privatliv og backup](#16-sikkerhed-privatliv-og-backup)
17. [Begrænsninger og fejlfinding](#17-begrænsninger-og-fejlfinding)

---

## 1. Kom i gang (macOS)

Du skal bruge **Python 3.10 eller nyere** (`python3 --version`) og gerne Visual Studio Code.
Python fås fra python.org eller via Homebrew (`brew install python`).

```bash
cd ~/projects/fo_hitster          # projektmappen

# Virtuelt Python-miljø (én gang)
python3 -m venv .venv
source .venv/bin/activate          # skal gøres i hvert nyt terminalvindue

# Afhængigheder (én gang)
pip install -r requirements.txt

# Første build: opretter en tom songs.xlsx og et tomt id-register
python3 tools/build.py
```

Prøv hele systemet i mappen `demo/`, uden at røre dine rigtige filer. De første (op til 12) færdige
sange fra `songs.xlsx` kommer forrest med deres egne kortnumre, så testkortene spiller rigtig musik.
Rigtige sange, hvor kun årstallet mangler, kommer også med. Årstallet vises som "?" på testkortet,
men sangen er stadig ufuldstændig i den rigtige build. Resten fyldes op med syntetiske testsange,
inklusive bevidste fejl til valideringen:

```bash
python3 tools/build.py --demo
python3 -m http.server 8000 -d demo/site
```

Åbn http://localhost:8000/?id=0001 i browseren. Testkortene ligger i `demo/print/`.

**VS Code:** Åbn mappen, og vælg `.venv` som Python-fortolker (⌘⇧P → *Python: Select Interpreter*).
Under *Terminal → Run Task…* ligger færdige opgaver: build, validering, testark, lokal hjemmeside og
tests. ⌘⇧B kører build.

---

## 2. Daglig brug – én kommando

```bash
source .venv/bin/activate
python3 tools/build.py
```

`build.py` gør fem ting i rækkefølge:

1. **Tildeler permanente id'er** til nye sange og gemmer dem i `songs.xlsx`. Først tages en
   sikkerhedskopi i `data/backups/`.
2. **Validerer** databasen. Den fulde rapport skrives til `reports/rapport.md`.
3. **Genererer JSON** til hjemmesiden: `docs/data/songs.json`, `docs/data/answers.json`,
   `docs/site-config.js` og `docs/theme.css`.
4. **Genererer spillekort**: `print/tonatid-kort-alle.pdf`, og hvis der er nogen, også
   `print/tonatid-kort-nye-<dato>.pdf`. Trinnet springes over, indtil den permanente adresse er sat.
5. **Viser statistik**, også fordelingen i forhold til målet på 599 sange.

Brug `--no-cards` for at springe PDF'erne over.

Luk `songs.xlsx` i Excel, før du kører build. Scriptet nægter at skrive i en åben fil.

---

## 3. Tilføj sange i Excel

Åbn `songs.xlsx`, arket **songs**. Kolonnerne er:

| Kolonne | Felt | Påkrævet | Indhold |
|---|---|---|---|
| A | `id` | – | Kortnummer. **Lad feltet være tomt** – build udfylder det. |
| B | `artist` | ja | Kunstner eller gruppe |
| C | `title` | ja | Sangtitel |
| D | `year` | ja | Oprindeligt udgivelsesår, fx `1985` |
| E | `spotify` | ét af E/F | Direkte link til sangen (`https://open.spotify.com/track/…`) |
| F | `youtube` | ét af E/F | Direkte link (`https://www.youtube.com/watch?v=…` eller `https://youtu.be/…`) |
| G | `album` | nej | Album eller udgivelse |
| H | `genre` | nej | Genre |
| I | `language` | nej | Sprog |
| J | `source` | nej | Kilde til udgivelsesåret |
| K | `verified` | nej | `ja`, når året er kontrolleret |
| L | `notes` | nej | Interne noter. Kommer aldrig på hjemmesiden. |

- Du kan tilføje en sang, selvom der mangler oplysninger. Den får et id, men er **ufuldstændig**:
  den kommer hverken på hjemmesiden eller på kort, før de påkrævede felter er udfyldt. Ufuldstændige
  rækker er lyserøde i Excel og står i rapporten.
- **Spotify-link:** Højreklik på sangen i Spotify → *Del* → *Kopiér link til sang*. Sporingskoder som
  `?si=…` fjernes automatisk. Album-, playliste- og `spotify.link`-links afvises.
- **YouTube-link:** Kopiér adressen fra videoen. `youtu.be`-, `m.youtube.com`-, `music.youtube.com`- og
  `shorts`-links omskrives automatisk. Et `&t=…`-starttidspunkt bevares.
- Færøske bogstaver (á í ó ú ý æ ø ð) håndteres overalt. Tekst kopieret på en Mac bliver normaliseret
  (NFC), så "ð" altid er ét tegn.
- **Sortér kun via filterpilene i række 1**, så hele rækken flytter med.
- Undgå billeder og diagrammer i filen. Formler, farver og filtre bevares, når scriptet gemmer.

### Indsæt en hel liste på én gang

Har du en liste i et regneark eller en tekstfil (kolonner adskilt af tabulator – det får man, når man
kopierer celler fra Excel, Numbers eller Google Sheets):

```bash
python3 tools/import_songs.py --clipboard --check   # kopiér cellerne (⌘C) først – viser kun, hvad der sker
python3 tools/import_songs.py --clipboard           # tilføjer sangene nederst i songs.xlsx
python3 tools/import_songs.py liste.tsv             # … eller fra en fil
python3 tools/build.py                              # giver dem kortnumre og validerer
```

- Har første linje overskrifter (`artist`, `title`, `year`, `spotify`, `youtube`, `album` …), bruges de.
  Ellers genkendes links og årstal automatisk, og de to første tekstfelter er kunstner og titel.
- En linje med kun et årstal eller et link hører til sangen ovenover.
- Sange, der allerede findes (samme link, eller samme kunstner og titel), springes over. Det samme gør
  en sang, der står to gange i listen.
- Links renses (`?si=…` fjernes), og teksten NFC-normaliseres. Navne rettes **ikke** – de skrives
  præcis, som de står i listen. Der laves en sikkerhedskopi først.

### Hent årstal og navne fra Spotify (valgfrit)

`tools/spotify_lookup.py` slår hver sangs Spotify-link op i Spotifys Web API og henter
udgivelsesdato, album og kunstnerens og sangens officielle stavemåde. Det kører **kun på din
computer** – hjemmesiden bruger aldrig API'et og har ingen nøgler.

> **Vigtigt – Spotifys årstal er ikke altid det rigtige.** Spotify oplyser datoen for den
> *udgivelse*, sangen ligger på – ikke nødvendigvis sangens oprindelige år. Opsamlinger,
> genudgivelser og gamle færøske plader, der først er lagt på Spotify mange år senere, giver et for
> sent årstal. Gennemgå derfor årstallene, især for ældre sange, og skriv `ja` i `verified`, når et
> årstal er kontrolleret.

**Det gør værktøjet for at undgå forkerte årstal:**

- Udfylder kun **tomme** felter (`year`, `album`, `source`). Et årstal, du selv har skrevet, overskrives
  aldrig – en afvigelse nævnes kun i rapporten. `verified` røres aldrig.
- Søger efter andre udgivelser af samme sang (samme kunstner og titel) og bruger den **ældste**. Har du
  linket til en opsamling, og det oprindelige album også ligger på Spotify, bruges albummets år.
- Bruger **aldrig** årstallet fra en opsamling, en udgivelse, hvis navn ligner en opsamling eller
  genudgivelse ("Best of", "Tey bestu", "Úrval", "Remastered", "Deluxe", "Live" …), eller en særlig
  version (live, remix, remaster). Så skrives i stedet en bemærkning i `notes`, fx
  *"Spotify-tjek: kun fundet på opsamlingen 'X' fra 2009 – sangen er altså fra 2009 eller før"*.
- Skriver i `source`, hvor årstallet kommer fra, fx *"Spotify: 'Plátan' (album, 1987-05-01) – ikke
  verificeret"*.
- Melder mulige **forkerte links**: en anden kunstner (måske en coverversion), en helt anden titel,
  et nummer, der ikke findes længere, eller et nummer, der ikke kan afspilles i landet i
  `spotify.market` (standard DK).
- **Kunstnernavne:** Viser, hvor Spotify staver kunstneren anderledes (store/små bogstaver,
  mellemrum, accenter eller mulige stavefejl som "Faoe5" → "Faroe5"). De rettes kun med
  `--apply-names`, og det gamle navn noteres i `notes`. Dine accenter bevares, hvis Spotify har tabt
  dem, og ekstra ord som "Chase FO" eller "Hallur" for "Hallur Joensen" regnes for samme kunstner.
- **Titler rettes aldrig automatisk.** Spotifys titler har tit stavefejl, "Hvert Ord Med Stort" og
  tilføjelser som "(Duett við …)" eller " - Bonus". Afvigelser vises kun i en liste – ret selv i Excel,
  hvis det er *din* titel, der er forkert.

```bash
python3 tools/spotify_lookup.py --check          # vis, hvad der ville ske – skriv intet
python3 tools/spotify_lookup.py                  # udfyld tomme felter (år, album, kilde) + notes
python3 tools/spotify_lookup.py --apply-names    # … og ret også kunstnernavne efter Spotify
python3 tools/spotify_lookup.py --ids 0003-0040  # kun nogle kort
python3 tools/spotify_lookup.py --refresh        # spørg Spotify igen i stedet for at bruge cachen
python3 tools/build.py                           # bagefter
```

Alt står også i `reports/spotify.md`. Svarene gemmes i `data/spotify_cache.local.json`, så næste
kørsel ikke spørger Spotify igen (og ikke kræver nøgler). Der sendes én forespørgsel pr. sang plus én
søgning, med en lille pause imellem.

**Nøgler (én gang):**

1. Log ind på <https://developer.spotify.com/dashboard> → **Create app**. Spotify kræver (siden 2026),
   at ejeren af en udviklerapp har **Spotify Premium**, og reglerne for udviklerapps ændres jævnligt.
2. Udfyld navn og beskrivelse. *Redirect URI* er påkrævet, men bruges ikke: skriv fx
   `http://127.0.0.1:8888/callback`. Vælg **Web API**, og gem.
3. Åbn appens **Settings**, og kopiér **Client ID** og **Client secret**.
4. Indsæt dem i `spotify.local.json` i projektmappen (filen oprettes første gang, du kører værktøjet):
   ```json
   { "client_id": "…", "client_secret": "…" }
   ```
   eller i terminalen: `export SPOTIFY_CLIENT_ID=… SPOTIFY_CLIENT_SECRET=…`

`spotify.local.json` står i `.gitignore`, og værktøjet nægter at bruge den, hvis den ikke gør. **Del
aldrig nøglerne** – heller ikke i en chat – og læg dem aldrig i git. Er de blevet delt, så lav en ny
*Client secret* under appens Settings.

---

## 4. Permanente kortnumre

Kortnummeret (`0001`, `0002`, …) er trykt på kortet og står i QR-koden. Derfor:

- Et nummer ændres **aldrig**, heller ikke ved sortering eller redigering.
- Nye sange får altid nummeret efter det **højeste nummer, der nogensinde er udstedt**.
- Et nummer **genbruges aldrig**, heller ikke hvis sangen slettes.
- Numre gemmes som tekst, så foranstillede nuller bevares. Skriver nogen `42` i id-kolonnen, bliver det
  til `0042`.

Det sikres af registret `data/id_registry.json`. Det indeholder kun numre og datoer (ingen titler), så
det kan ligge i git. **Slet det aldrig**, og commit det sammen med hjemmesiden.

Sikkerhedsnet:

- Dublerede id'er stopper build, indtil de er rettet.
- Er rækker blevet blandet, fx ved at sortere kun én kolonne, advarer build. Det sker, når et korts
  tidligere sang står ved et andet nummer, eller når mange kort skifter sang på én gang. Kontrollen
  bruger den lokale fil `data/snapshot.local.json`.
- Ændres kunstner, titel eller år på et kort, der er markeret som printet, advarer build: kortet skal
  genprintes.
- Før hver gang scriptet skriver i Excel, gemmes en kopi i `data/backups/` (de seneste 30 beholdes).

---

## 5. Validering og statistik

```bash
python3 tools/validate_songs.py          # ændrer intet
python3 tools/validate_songs.py --all    # vis alle linjer i terminalen
```

Kontrollerer dubletter, dublerede id'er, manglende titel, kunstner og årstal, ugyldige årstal,
manglende musiklinks, forkert URL-format, samme link på flere kort og **mulige dubletter med små
forskelle i stavning**. Det sidste ignorerer accenter (ð/d, ø/o), store/små bogstaver, tegnsætning og
parenteser som "(live)". "Vísa 1" og "Vísa 2" regnes ikke for dubletter.

Den melder også **kunstnernavne skrevet på flere måder**, fx "Terji & føstufressar" / "Terji &
Føstufressar" eller "Faroe5" / "Faroe 5". Navnet trykkes på kortet præcis, som det står i Excel, så
stav det ens.

Statistikken viser antal sange (i alt, færdige, ufuldstændige), fordeling pr. årti og pr. kunstner,
antal Spotify- og YouTube-links, verificerede udgivelsesår og fordelingen i forhold til målene i
`config.json` → `distribution_targets`. Den fulde rapport ligger i `reports/rapport.md` (åbn den i VS
Code og tryk ⌘⇧V for forhåndsvisning).

---

## 6. JSON-databasen

```bash
python3 tools/generate_json.py           # tildel id'er + validér + skriv JSON
python3 tools/generate_json.py --check   # vis kun, hvad der ville ske
```

Der skrives fire filer:

- **`docs/data/songs.json`** – den offentlige fil, som hjemmesiden bruger. Den indeholder kun færdige
  sange og som standard **kun links**:
  ```json
  {
  "0001":{"spotify":"https://open.spotify.com/track/…","youtube":null},
  "0002":{"spotify":null,"youtube":"https://www.youtube.com/watch?v=…"}
  }
  ```
  Kunstner, titel og år er bevidst udeladt, fordi **alle besøgende kan læse filen**. Vil I have dem
  med, så tilføj `"artist", "title", "year"` i `website.public_fields`. Så kan nysgerrige spillere slå
  svarene op.
- **`docs/data/answers.json`** – årstal, kunstner og titel til **Tak eitt kort** (spil uden kort),
  **kodet** pr. kortnummer, så de ikke kan læses ved et kig i filen. Det er ikke kryptering:
  afkodningen står i `app.js`, så en, der vil snyde, kan finde svarene. Slå det fra med
  `"play_without_cards": false` i `website` – så slettes filen ved næste build, og knappen forsvinder.
- **`reports/songs_full.json`** – alle felter i det fulde format (lokal, ikke offentlig).
- **`docs/site-config.js`** og **`docs/theme.css`** – navn, standardtjeneste og farver fra `config.json`.

Alle filer er UTF-8 med rå færøske bogstaver.

---

## 7. Hjemmesiden og lokal test

Hjemmesiden ligger i `docs/` og består af `index.html` (forside og viderestilling), `rules.html`
(spilleregler), `style.css` og `app.js`. Al tekst er på færøsk, og alle stier er relative. Det
virker derfor både som GitHub Pages-projektside og på eget domæne.

**Sådan virker et scannet kort** (`https://…/?id=0235`):

1. `app.js` læser id'et fra adressen (`235`, `0235` og `#235` accepteres).
2. Sangen slås op i `data/songs.json`.
3. Brugerens valg findes i `localStorage`: Sjálvvirkið (automatisk), Spotify eller YouTube.
   Standard er Spotify.
4. Siden viderestiller med `window.location.replace()`. Den viser kun "Opnar sangin…" og aldrig titel,
   kunstner eller år.
5. Den alternative tjeneste bruges **kun**, hvis det foretrukne link mangler i databasen. Systemet kan
   ikke se, om en sang er fjernet fra Spotify eller YouTube.
6. Er siden der stadig efter 1,5 sekund (`website.fallback_delay_ms`), vises en stor knap:
   **Opna í Spotify/YouTube**.

Der viderestilles kun til `open.spotify.com`, `www.youtube.com`, `youtube.com`, `m.youtube.com`,
`music.youtube.com` og `youtu.be` over HTTPS. Fejl vises på færøsk: ugyldigt nummer, ukendt nummer,
manglende link, ikke-godkendt link, manglende JSON-fil, ødelagt JSON og netværksfejl (med "Royn aftur").

**Indtastet kortnummer** (feltet "Riggar QR-kotan ikki?" på forsiden):

1. Ved tryk på **Spæl** åbnes sangen **i en ny fane** (samme valg af tjeneste og samme regler for
   alternativt link som ovenfor). Forsiden bliver stående, og der står fx "Kort 0012 varð opnað í
   Spotify".
2. Har telefonen Spotify- eller YouTube-appen, er det telefonen (styresystem, browser og appens
   indstillinger), der afgør, om linket åbner i appen eller i browseren. Siden forsøger ikke at
   tvinge appen frem.
3. Browsere tillader kun en ny fane direkte i trykket. Derfor henter forsiden `songs.json` på
   forhånd. Er den ikke hentet endnu, eller blokerer browseren den nye fane, vises i stedet knappen
   **Opna kort 0012 í Spotify** – et almindeligt link, der åbner i en ny fane.

**Tak eitt kort** (spil uden kort, ved bordet med telefon eller computer):

1. Knappen på forsiden trækker et tilfældigt kort, som ikke har været trukket i denne fane. Når alle
   kort er brugt, begyndes forfra (aldrig med det kort, der lige har været).
2. Et vindue viser kortnummeret og en knap, **Opna í Spotify/YouTube**, der åbner sangen **i en ny
   fane** efter brugerens valg (samme regler for alternativ tjeneste som ovenfor). Forsiden bliver
   stående i den første fane.
3. **Vís svarið** viser årstal, kunstner og titel (afkodet fra `data/answers.json`). **Næsta kort**
   trækker det næste.
4. Kun kort med både svar og et gyldigt link kan trækkes. Trukne kort og det åbne kort huskes i
   `sessionStorage`, så kortet ikke går tabt, hvis telefonen genindlæser fanen, mens man er i
   Spotify. Lukkes fanen, begynder en ny runde.

**Sjálvvirkið** (automatisk) følger rækkefølgen i `website.auto_order`. Den kan ændres centralt for alle,
der står på automatisk. Det er nyttigt, hvis I fx vil skifte til YouTube først.

**Lokal test på computeren:**

```bash
python3 -m http.server 8000 -d docs
# åbn http://localhost:8000/   og   http://localhost:8000/?id=0001
```

Åbn ikke `index.html` direkte som fil. Browseren må ikke hente JSON fra `file://`.

**Test på telefonen:** Telefonen skal være på samme wifi. Kør `python3 tools/build.py --demo` og derefter
`python3 -m http.server 8000 -d demo/site`, og scan et testkort fra `demo/print/`. Demo-kortenes
QR-koder peger på computerens netværksadresse, fx `http://192.168.1.20:8000/`. macOS spørger måske, om
Python må modtage forbindelser – svar ja.

---

## 8. Spillekort (PDF)

```bash
python3 tools/generate_cards.py                         # alle færdige kort
python3 tools/generate_cards.py --ids 0042              # ét kort
python3 tools/generate_cards.py --ids 0001-0024,0100    # interval og enkelte
python3 tools/generate_cards.py --new                   # kort, der ikke er printet endnu
python3 tools/generate_cards.py --new --mark-printed    # … og markér dem som printet
python3 tools/generate_cards.py --unmark-printed 0010-0012
python3 tools/generate_cards.py --test-sheet            # testark
python3 tools/generate_cards.py --test-cards            # alle kort som TESTKORT
python3 tools/generate_cards.py --ids 0001-0012 --out ~/Desktop/kort.pdf
```

PDF'erne lægges i `print/`. Hver forside-side efterfølges af den tilhørende bagside-side.

**Produktionskort kræver en permanent adresse.** Indtil `website.permanent_url` er sat til
hjemmesidens endelige HTTPS-adresse, nægter scriptet at lave produktionskort. Lokale adresser,
IP-adresser og pladsholdere som `example.com` afvises.
**Testkort** (`--test-cards`, `--test-sheet`) må bruge en midlertidig adresse (`--url …`,
`website.test_url` eller computerens netværksadresse). De mærkes tydeligt: rødt TEST-bånd, "TEST" ved
kortnummeret, vandmærke på bagsiden, `TEST-` i filnavnet og "TESTKORT – IKKE TIL PRODUKTION" i
sidefoden. De kan ikke markeres som printet.

**Arbejdsgang for nye kort:**

1. Tilføj sange i Excel → `python3 tools/build.py`.
2. `python3 tools/generate_cards.py --new --mark-printed` → print PDF'en.
3. Commit og push (se afsnit 10), så de nye kort virker på hjemmesiden.

`--mark-printed` skriver i `data/printed.json`, som også bruges af `--new`. Gik printet galt, så brug
`--unmark-printed`.

**Kortenes design** er det samme for alle kort:

- **Forside:** mørkeblå baggrund, Tónatíð-logo (lydbølger formet som et færøsk fjeldlandskab over en
  rød tidslinje), stor QR-kode på en hvid flade og kortnummeret. Intet, der afslører sangen.
- **Bagside:** cremefarvet baggrund med kunstner øverst, **årstallet stort i midten**, en rød tidslinje,
  titlen i kursiv og kortnummeret nederst mellem to små strikkemotiver (inspireret af færøsk
  bindingarmynstur). Lange navne og titler gøres mindre og brydes over flere linjer. Er de stadig for
  lange, forkortes de med … (scriptet skriver hvilke).
- Skrifttyperne Fira Sans og DM Serif Display (SIL Open Font License, `fonts/`) indlejres i PDF'en og
  har alle færøske bogstaver. Scriptet kontrollerer det ved start.
- QR-koden er vektorgrafik med fejlkorrektion Q (tåler ridser og genskin) og 4 moduler hvid margen. Ved
  60 mm-kort er QR-fladen 34 mm og et modul ca. 0,8–0,9 mm. Scriptet advarer under 0,5 mm.

---

## 9. Dobbeltsidet print, skæring og laminering

**Layout:** A4 med 3 × 4 = **12 kort pr. ark** ved 60 × 60 mm. Der er 4 mm mellemrum og mindst 6 mm
printermargen, og layoutet er centreret, så bagsiderne kan spejles præcist. Bagsiderne står spejlet
(lang kant: kolonnerne byttes om; kort kant: rækkerne). Forsidens mørkeblå kant er selve skærelinjen.
Bagsiden har 1,5 mm ekstra baggrund (bleed), så en lille forskydning ved dobbeltsidet print ikke giver
hvide kanter.

### Printerindstillinger

| Indstilling | Værdi |
|---|---|
| Papir | A4, gerne 160–250 g/m² mat (tykt papir skinner mindre igennem) |
| Skalering | **100 % / Faktisk størrelse**. Aldrig "Tilpas til side". |
| Dobbeltsidet | **Ja – lang kant** (`print.duplex = "long-edge"`) |
| Farve | Farve, høj kvalitet |
| Sider | Hele PDF'en: side 1 = forsider, side 2 = bagsider, side 3 = forsider … |

Uden automatisk dobbeltsidet print: print de ulige sider, læg bunken i igen som printeren kræver, og
print de lige sider.

### Testark – gør det først

```bash
python3 tools/generate_cards.py --test-sheet
```

1. Print side 1–2 dobbeltsidet med indstillingerne ovenfor.
2. Den 100 mm lange streg på side 1 skal måle præcis 100 mm. Ellers skalerer printeren.
3. Hold arket op mod lyset. Hvert felt skal have samme bogstav og tal på begge sider (A1 bag A1), og
   "↑ OP" skal vende samme vej.
   - Står bagsiden på hovedet eller byttet om: skift mellem lang og kort kant i printerdialogen,
     eller sæt `print.duplex` til `"short-edge"`.
4. Krydsene skal dække hinanden. Mål forskydningen på mm-skalaen, og skriv den i
   `print.back_offset_mm`, fx `[1.0, -0.5]` (positiv x = flyt bagsiden mod højre, positiv y = op).
5. Side 3–4 er 12 testkort. Laminér dem, og prøv at scanne QR-koderne med flere telefoner.

### Skæring og laminering

- Skær langs de tynde grå skærelinjer. De ligger præcis på kortkanten og fortsætter ud i margen og
  mellemrum. Rullesaks eller skæremaskine giver det pæneste resultat.
- Indstil `print.cut_guides`: `"lines"` (standard), `"marks"` (kun korte mærker i margenen) eller
  `"none"`.
- **Laminering:** Den mest holdbare metode er at skære kortene ud først, lægge dem i lamineringslommen
  med ca. 5 mm afstand, laminere og så skære igen med 2–3 mm kant. Så er kanten forseglet. Hurtigere:
  laminér hele arket og skær bagefter (kanterne er så ikke forseglede).
- Indholdet holder sig 4,5 mm fra kanten (`card.safe_margin_mm`), så unøjagtig skæring ikke rammer tekst
  eller QR-kode.

---

## 10. Publicering på GitHub Pages

Hjemmesiden er fuldstændig statisk og gratis at hoste på GitHub Pages: ingen server, ingen
API-nøgler, ingen hemmeligheder.

**Status:** Siden ligger på <https://nielsaki.github.io/tonatid/> (repository `nielsaki/tonatid`,
GitHub Pages fra `main` → `/docs`), og `permanent_url` er sat til den adresse. Vejledningen herunder
beskriver, hvordan det blev sat op.

### Første gang

1. Opret et **offentligt** repository på github.com, fx med navnet `tonatid`.
   (Gratis GitHub Pages kræver et offentligt repository – se afsnit 16 om, hvad der er offentligt.)
2. I projektmappen:
   ```bash
   git add .
   git commit -m "Tónatíð: første udgave"
   git remote add origin https://github.com/<brugernavn>/tonatid.git
   git push -u origin main
   ```
3. På GitHub: **Settings → Pages → Build and deployment → Source: Deploy from a branch**,
   **Branch: `main`**, mappe **`/docs`** → *Save*.
4. Efter et minut eller to ligger siden på `https://<brugernavn>.github.io/tonatid/`. Kontrollér at
   **Enforce HTTPS** er slået til.
5. Skriv adressen i `config.json`:
   ```json
   "permanent_url": "https://<brugernavn>.github.io/tonatid/"
   ```
6. Kør `python3 tools/build.py`. Nu kan der laves produktionskort.

### Eget domæne (anbefales)

QR-koderne er trykt for altid. Et domæne, som I selv ejer (fx `tonatid.fo`), gør jer uafhængige af
GitHub-brugernavn og repository-navn. Opret filen `docs/CNAME` med domænet (én linje), og ret DNS hos
domæneudbyderen efter GitHubs vejledning (*Settings → Pages → Custom domain*). Brug så det domæne som
`permanent_url`. **Beslut adressen, før det første kort printes**: ændres den bagefter, virker de
gamle kort kun, hvis den gamle adresse stadig fører til siden. Build advarer om det.

Starter I på `github.io` og tilføjer et eget domæne senere, viderestiller GitHub Pages normalt den gamle
`github.io`-adresse til domænet – så længe repository og brugernavn ikke ændres eller slettes. Afprøv
det med et printet kort, før I stoler på det.

### Opdatering

Efter ændringer i Excel:

```bash
python3 tools/build.py
git add docs data/id_registry.json data/printed.json
git commit -m "Opdatér sange"
git push
```

GitHub Pages opdaterer siden automatisk inden for et par minutter.

---

## 11. Ændr musiklinks uden at genprinte

Kortet indeholder kun kortnummeret. Linket ligger i `songs.json`. Forsvinder en sang fra Spotify,
eller findes der en bedre YouTube-video:

1. Ret linket i `songs.xlsx` (id'et skal blive stående).
2. `python3 tools/build.py --no-cards`
3. Commit og push `docs/` – kortet virker med det nye link med det samme.

Mangler Spotify-linket helt, bruges YouTube-linket automatisk, og omvendt. Kun ændringer i kunstner,
titel eller årstal kræver nyt print af kortet.

---

## 12. Konfiguration (config.json)

Alt, der kan ændres, står i `config.json`. Felter, der starter med `_`, er forklaringer.

| Sektion | Felt | Betydning |
|---|---|---|
| `game` | `name`, `subtitle` | Spillets navn (kort, hjemmeside, PDF) og undertitel |
| `website` | `permanent_url` | **Permanent hjemmesideadresse** i QR-koderne. Tom = kun testkort |
| | `test_url` | Midlertidig adresse til testkort (tom = computerens netværksadresse) |
| | `default_service` | Standardmusiktjeneste: `spotify`, `youtube` eller `auto` |
| | `auto_order` | Rækkefølgen for "Sjálvvirkið" |
| | `fallback_delay_ms` | Ventetid, før den manuelle knap vises |
| | `public_fields` | Felter i den offentlige JSON |
| | `play_without_cards` | `true` = knappen **Tak eitt kort** og kodede svar i `docs/data/answers.json` |
| `paths` | `songs_xlsx` … | Placering af filer. Kan være absolutte stier, fx en Dropbox-mappe |
| | `spotify_credentials`, `spotify_cache` | Spotify-nøgler og -cache (lokale, ignoreres af git) |
| `ids` | `min_digits` | Cifre i kortnumre (4 → `0001`; over 9999 bliver det automatisk 5 cifre) |
| `validation` | `year_min`, `year_max` | Gyldige årstal (`null` = indeværende år) |
| | `require_verified` | `true` = kun verificerede årstal kommer på kort |
| | `similarity_threshold` | Hvor ens navne skal være for at blive meldt som mulig dublet |
| `card` | `size_mm` | **Kortstørrelse** (kvadratisk, standard 60) |
| | `qr_size_mm` | **QR-kodens størrelse** inkl. hvid margen |
| | `qr_error_correction` | L, M, Q eller H |
| | `safe_margin_mm` | Afstand fra kortkant til indhold |
| | `front_bleed_mm`, `back_bleed_mm` | Baggrund ud over kortkanten |
| `print` | `paper` | `A4` eller `Letter` |
| | `printer_margin_mm` | **Printermargen** |
| | `gap_mm` | **Afstand mellem kort** |
| | `columns`, `rows` | `"auto"` eller et tal |
| | `duplex` | `long-edge` eller `short-edge` |
| | `back_offset_mm` | Korrektion af bagsider fra testarket |
| | `cut_guides` | `lines`, `marks` eller `none` |
| `colors` | `navy`, `cream`, `white`, `red`, `muted`, `cut_line` | **Farver** på kort og hjemmeside |
| `fonts` | … | TrueType-filer til PDF'en |
| `spotify` | `market` | Land for Spotify-opslaget (kan sangen afspilles der?), fx `DK` |
| | `search_versions` | Søg efter andre udgivelser og brug den ældste (anbefales) |
| | `pause_seconds` | Pause mellem forespørgsler til Spotify |
| `distribution_targets` | … | Målfordeling pr. periode (kun til statistik) |

Efter en ændring: `python3 tools/build.py`.

---

## 13. Design og kortstørrelse

- **Kortstørrelse:** Ret `card.size_mm` (fx 55 eller 65). Hele designet skaleres med, og antallet af kort
  pr. ark beregnes automatisk. Tilpas evt. `card.qr_size_mm` (ca. 55–60 % af kortet), og lav et nyt testark.
- **Farver:** Ret `colors`, og kør build. Kort og hjemmeside følger med (`docs/theme.css`).
- **Navn:** Ret `game.name`. Kortene og sidens titel følger med. Logofilerne `docs/assets/logo*.svg`,
  web-skrifttyper og iPhone-ikonet genskabes med
  `pip install -r requirements-dev.txt && python3 tools/make_web_assets.py`.
- **Skrifttyper:** Læg andre `.ttf`-filer i `fonts/`, og ret `fonts` i config. Scriptet afviser
  skrifttyper uden alle færøske bogstaver.
- **Kortenes layout** findes i `tools/generate_cards.py` (`draw_front` og `draw_back`). Hjemmesidens
  udseende findes i `docs/style.css`.

---

## 14. Tests

```bash
source .venv/bin/activate
python3 -m unittest discover -s tests -v      # Python: 82 tests
node --test tests/app.test.mjs                # hjemmesidens logik: 17 tests (kræver Node)
```

Valgfri udvidet test:

```bash
pip install -r requirements-dev.txt           # aflæser QR-koderne i den færdige PDF med OpenCV
npm install --no-save playwright-core         # browsertest i Google Chrome
node tests/browser.e2e.mjs                    # 20 scenarier, mobil og computer
```

Testene bruger kun syntetiske, TEST-mærkede data i midlertidige mapper og rører ikke jeres filer. De
dækker: ID-tildeling, sortering, ingen genbrug efter sletning, nye sange, validering, URL-normalisering,
dubletter, kunstnernavne stavet forskelligt, import af lister, Spotify-opslaget (med en falsk
Spotify-server: årstal, opsamlinger, navne, 404/401/403/429, cache, nøgler), færøske tegn, JSON,
statistik, QR (genereret og aflæst), PDF (sideantal, indlejrede
skrifttyper, spejling ved lang og kort kant), produktionsspærring uden permanent adresse,
viderestilling, valg af tjeneste, alternativt link, alle fejlsituationer, manuel indtastning (ny fane) og
mobillayout.

**Test også selv på rigtige telefoner før produktion** (iPhone og Android). Hvordan en
viderestilling opfører sig – om Spotify- eller YouTube-appen åbner direkte, og om musikken starter af
sig selv – **afhænger af telefonens styresystem, browseren, om appen er installeret og om man er logget
ind, og af musiktjenesten**. Det kan hjemmesiden ikke styre, og den forsøger ikke at omgå
tjenesternes begrænsninger. Derfor vises den manuelle knap.

---

## 15. Projektstruktur

```
fo_hitster/
├── docs/                     ← HJEMMESIDEN (det eneste, GitHub Pages viser)
│   ├── index.html            forside + viderestilling
│   ├── rules.html            spilleregler (færøsk)
│   ├── style.css, app.js
│   ├── theme.css, site-config.js     genereres fra config.json
│   ├── data/songs.json       genereres – kun links
│   ├── data/answers.json     genereres – kodede svar til "Tak eitt kort"
│   ├── assets/               logo.svg, mark.svg, favicon, web-skrifttyper
│   └── .nojekyll
├── tools/
│   ├── build.py              alt i ét: id'er → validering → JSON → kort → statistik
│   ├── generate_json.py      id'er + validering + JSON
│   ├── validate_songs.py     validering + statistik (skriver intet i Excel)
│   ├── generate_cards.py     PDF-kort og testark
│   ├── import_songs.py       indsæt en hel liste sange (fra udklipsholder/fil)
│   ├── spotify_lookup.py     valgfrit: årstal/album/navne fra Spotify (lokalt)
│   ├── core.py               fælles kode
│   ├── make_test_data.py     syntetiske testdata
│   └── make_web_assets.py    web-skrifttyper, logo, ikon (valgfri)
├── data/
│   ├── id_registry.json      permanent nummerregister (commit!)
│   ├── printed.json          printede kort (commit)
│   ├── snapshot.local.json   lokal kontrolfil (ignoreres)
│   ├── spotify_cache.local.json  svar fra Spotify (ignoreres)
│   └── backups/              automatiske kopier af songs.xlsx (ignoreres)
├── fonts/                    TTF-skrifttyper + licenser (OFL)
├── tests/                    Python-, Node- og browsertests
├── print/                    genererede PDF'er (ignoreres)
├── reports/                  rapport.md, songs_full.json (ignoreres)
├── demo/                     --demo-afprøvning (ignoreres)
├── songs.xlsx                SANGDATABASEN (ignoreres af git – se afsnit 16)
├── spotify.local.json        HEMMELIGE Spotify-nøgler (ignoreres af git)
├── config.json
├── requirements.txt, requirements-dev.txt
└── .gitignore
```

Hjemmesiden ligger i `docs/` og ikke i roden. Så kan Excel-filen, værktøjerne, PDF'erne og rapporterne
aldrig blive vist på hjemmesiden ved et uheld. GitHub Pages understøtter `/docs` direkte.

---

## 16. Sikkerhed, privatliv og backup

- **Den offentlige JSON kan læses af alle**, der besøger hjemmesiden (`…/data/songs.json`). Som
  standard indeholder den kun kortnumre og links. Et link afslører ikke titlen, før det åbnes.
- **Svarene til "Tak eitt kort"** (`…/data/answers.json`) er kodede, men ikke krypterede. De kan ikke
  læses ved et kig, men en, der vil snyde, kan afkode årstal, kunstner og titel – også til de trykte
  kort. Er det ikke i orden, så sæt `website.play_without_cards` til `false`.
- **Et offentligt repository kan læses af alle** på github.com. Derfor ignorerer `.gitignore` som
  standard `songs.xlsx` (interne noter og alle svar), `print/` og `reports/` (svarene på kortene),
  backups og `demo/`. Det, der committes – `docs/`, `tools/`, `data/id_registry.json` og
  `data/printed.json` – indeholder ingen noter og ingen titler i klartekst (kun de kodede svar
  ovenfor).
- Kontrollér altid med `git status`, før du committer, at `songs.xlsx` og PDF'er ikke er med.
- Hjemmesiden har ingen API-nøgler, adgangskoder eller brugerkonti. Det valgfri Spotify-opslag
  bruger dine egne nøgler i `spotify.local.json` (eller miljøvariabler) – den fil ignoreres af git, og
  værktøjet nægter at bruge den, hvis den ikke er ignoreret. Svar-cachen indeholder titler og ignoreres
  også.
- Hjemmesiden sender ingen henvisning (`referrer`) videre til Spotify/YouTube og gemmer kun ét valg i
  `localStorage` (`tonatid.service`). "Tak eitt kort" husker de trukne kort i `sessionStorage`, som
  slettes, når fanen lukkes. Der er ingen cookies og ingen statistik.

### Backup

`songs.xlsx` er projektets vigtigste fil og ligger **ikke** i git. Sørg selv for backup, fx:

- Læg den i Dropbox, og peg på den i `config.json`:
  `"songs_xlsx": "/Users/<dig>/Library/CloudStorage/Dropbox/Tónatíð/songs.xlsx"`.
- Eller brug et privat repository til data (GitHub Pages på private repositories kræver betalt
  abonnement).

`data/backups/` indeholder automatiske kopier (lokalt). `data/id_registry.json` skal committes:
uden det kan et slettet nummer i teorien blive genbrugt.

---

## 17. Begrænsninger og fejlfinding

| Problem | Løsning |
|---|---|
| "songs.xlsx ser ud til at være åben i Excel" | Gem og luk filen. Er Excel lukket, så slet den skjulte fil `~$songs.xlsx`. |
| "Produktionskort kan ikke laves endnu" | Sæt `website.permanent_url` (afsnit 10). Brug `--test-cards` imens. |
| Hjemmesiden viser "Sangskráin manglar" | `docs/data/songs.json` er ikke pushet, eller GitHub Pages peger ikke på `/docs`. |
| "Tak eitt kort" viser "Svarini (data/answers.json) finnast ikki" | Kør `python3 tools/build.py`, og push `docs/data/answers.json`. |
| "Kortið finst ikki" for et printet kort | Sangen er slettet eller ufuldstændig – se "Bemærkninger" i rapporten. |
| Bagsiderne passer ikke | Testark → `print.duplex` / `print.back_offset_mm` (afsnit 9). |
| Kortene er for små eller store | Printeren skalerer: vælg 100 % / faktisk størrelse. |
| QR-koden scanner dårligt | Mere lys, mindre genskin (mat laminat), eller større `card.qr_size_mm`. |
| Appen åbner ikke direkte | Afhænger af telefon, browser og app – tryk på knappen "Opna í …". |
| `ModuleNotFoundError` | `source .venv/bin/activate` og `pip install -r requirements.txt`. |
| "Spotify-nøglerne mangler" | Se "Hent årstal og navne fra Spotify" i afsnit 3. |
| "Spotify afviste nøglerne" | Kopiér Client ID og Client secret igen fra appens Settings. |
| "Spotify nægtede adgang (403)" | Ejeren af appen skal have Premium, og appen skal have Web API valgt. |
| "QUOTA_EXCEEDED" / 429 | Spotifys kvote er brugt op. Vent, og kør igen – cachen fortsætter, hvor der slap. |

Kendte begrænsninger:

- Hjemmesiden kan ikke se, om en sang er fjernet fra Spotify eller YouTube. Det skal opdages ved at
  spille, eller ved at klikke linkene igennem af og til. Lokalt melder `spotify_lookup.py --refresh`
  Spotify-numre, der ikke findes længere (YouTube kan ikke tjekkes).
- Får `spotify_lookup.py` fejlen "certifikat kunne ikke kontrolleres", bruger værktøjet selv macOS'
  certifikatliste; ellers dobbeltklik på *Install Certificates.command* i `/Applications/Python 3.x/`.
- Spotifys udgivelsesdatoer er ofte ikke sangens oprindelige år (se afsnit 3). Brug dem som forslag.
- Spotify og YouTube viser sangens titel på skærmen. Det er en spilleregel at lægge telefonen med
  skærmen nedad (se spillereglerne).
- Valget af tjeneste gemmes pr. telefon og browser.
- De færøske tekster på hjemmesiden og i spillereglerne bør læses korrektur af en, der har færøsk som
  modersmål.
