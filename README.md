# AI-nieuwsscan

Scant twee keer per dag nieuwsfeeds uit binnen- en buitenland, houdt de AI-gerelateerde
artikelen over en bouwt daarmee een overzichtspagina. Onderdeel van
[Het masker van AI](https://www.lannoocampus.be/nl/het-masker-van-ai).

De site staat in `docs/` en wordt gepubliceerd via GitHub Pages.

## Hoe het werkt

Eén script, `ai_nieuwsscan.py`, doet alles en gebruikt enkel de Python
standaardbibliotheek. Geen installatie nodig.

```
python ai_nieuwsscan.py
```

De drie stappen:

1. **Ophalen.** Een 120-tal RSS-, Atom- en RSS 1.0-feeds uit Vlaanderen,
   Nederland, de VS, het VK, Europa en Azië, plus de AI-rubriek van VRT NWS
   die geen feed heeft en uit de pagina zelf gelezen wordt. De feeds staan in
   `FEEDS` en `TOPIC_PAGES` bovenaan het script. Elke feed krijgt een regio
   mee; die bepaalt het tabblad op de site.
2. **Filteren.** Artikelen van de voorbije zeven dagen die een AI-trefwoord
   bevatten in titel of samenvatting. De trefwoorden staan gegroepeerd in
   `AI_KEYWORDS`, in het Nederlands en het Engels: algemene begrippen, namen
   van bedrijven en modellen, infrastructuur zoals chips en datacenters, en
   toepassingen. Feeds die enkel over AI gaan (`filter=False`) worden niet
   gefilterd: daar komt alles binnen.
3. **Bouwen.** De pagina toont de voorbije week, gegroepeerd per dag, met
   tabbladen per regio, een zoekveld en een bronfilter. Een tabblad heeft een
   eigen link, bijvoorbeeld `#vs` of `#vlaanderen`. Elke kaart toont bij
   welke scan hij erbij kwam, en de publicatiedatum kleurt volgens hoe recent
   het artikel is. Nieuwe artikelen komen erbij, bestaande blijven staan.

`ai_artikelen.json` is het archief en bewaart alles, ook wat van de pagina
verdwenen is. Verlies je dat bestand, dan leest het script de bestaande pagina
terug in en gaat het gewoon verder.

## Opties

| Optie | Wat het doet |
|---|---|
| `--days 14` | Hoe ver terug nieuwe artikelen mogen dateren (standaard 7) |
| `--page-days 7` | Hoeveel dagen de pagina toont (standaard 31) |
| `--out pad.html` | Ander pad voor de pagina (standaard `docs/index.html`) |
| `--data pad.json` | Ander pad voor het archief |
| `--dry-run` | Toon wat erbij zou komen, schrijf niets weg |
| `--no-intro` | Haal geen openingszinnen op bij artikelen zonder samenvatting |
| `--archive` | Bewaar ook de ruwe feeds als tekstbestand per dag |
| `--workers 8` | Aantal feeds dat tegelijk opgehaald wordt |

## Automatisch

`.github/workflows/nieuwsscan.yml` draait de scan elke nacht, commit het
resultaat en publiceert de pagina. De workflow zet `TZ` op `Europe/Brussels`,
want zonder dat staat de runner op UTC en schuiven alle artikeltijden twee uur
op.

Je kan hem ook met de hand starten via het tabblad Actions.

## Lokaal draaien naast de workflow

De nachtelijke run commit `docs/index.html` en `ai_artikelen.json`. Draai je het
script ook op je eigen machine, dan wijzigen precies diezelfde twee bestanden,
en dan botst een `git pull` daarop. Gooi je lokale versie weg voor je haalt,
want het script bouwt ze toch opnieuw op:

```
git checkout -- docs/index.html ai_artikelen.json
git pull
python ai_nieuwsscan.py
```

Belandt er toch ooit een half samengevoegd archief in de repo, dan stopt het
script niet. Het meldt dat het bestand onleesbaar is en herstelt de artikelen
uit de bestaande pagina. Wat ouder is dan het venster van de pagina, gaat dan
wel verloren.

## Aandachtspunten

- Vrt.be verbreekt bij ongeveer vier op de tien verzoeken meteen de
  verbinding. Het script probeert daarom tot vijf keer met een oplopende
  wachttijd. Andere sites doen dit niet.
- De artikelpagina's van De Morgen geven geen samenvatting mee, dus die kaarten
  blijven kaal. Elk artikel wordt daarvoor hoogstens een keer opgehaald.
- Een feed die van URL verandert, geeft geen fout maar levert stilletjes nul
  artikelen. De tabel onderaan de pagina toont dat.
