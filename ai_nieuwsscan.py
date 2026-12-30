"""
AI-nieuwsscan in een keer: feeds ophalen, AI-artikelen filteren en de website
bouwen of aanvullen.

Dit script bundelt de stappen die eerder verdeeld zaten over rss_reader.py
(ophalen) en build_ai_page.py (filteren + HTML). Het verschil met de oude
aanpak: de website is cumulatief. Bestaat er al een pagina, dan blijven alle
eerdere artikelen staan en worden enkel de ontbrekende nieuwe items toegevoegd.

Dit bestand staat op zichzelf: het heeft geen andere scripts nodig en gebruikt
enkel de Python standaardbibliotheek. Feeds toevoegen of weghalen doe je in
FEEDS en TOPIC_PAGES hieronder.

Gebruik:
    python ai_nieuwsscan.py
    python ai_nieuwsscan.py --days 14
    python ai_nieuwsscan.py --out docs/index.html
    python ai_nieuwsscan.py --archive          # bewaart ook de ruwe .txt per feed
    python ai_nieuwsscan.py --dry-run          # toont wat er bij zou komen
"""

import argparse
import json
import os
import re
import sys
import time
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from html import escape, unescape
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

TODAY = date.today()

# Het moment van deze scan. Elk artikel dat erbij komt, krijgt dit mee als
# first_seen, zodat de site toont bij welke run een kaart verscheen. Oudere
# artikelen hebben daar enkel een datum (JJJJ-MM-DD) staan.
RUN_TIME = datetime.now().replace(second=0, microsecond=0)

# De site en het archief horen bij het script, niet bij de map van waaruit je
# het toevallig start. Zo bouwt een geplande taak altijd dezelfde site verder.
SCRIPT_DIR = Path(__file__).resolve().parent

# De pagina staat in docs/, de map die GitHub Pages publiceert.
DEFAULT_OUT = "docs/index.html"
DEFAULT_DATA = "ai_artikelen.json"
DEFAULT_DAYS = 7

# Hoeveel dagen de pagina toont. Het archief in het JSON-bestand houdt alles
# bij, ook wat van de pagina verdwijnt.
PAGE_DAYS = 7

# Aantal extra pogingen per bron bij een netwerkfout, en de basiswachttijd
# (die verdubbelt per poging: 0,5 - 1 - 2 - 4 seconden).
FETCH_RETRIES = 4
FETCH_BACKOFF = 0.5

# De tabbladen op de site. Elke feed hoort bij precies een regio.
BE, NL, VS, VK, EU, AZ = "Vlaanderen", "Nederland", "VS", "VK", "Europa", "Azië & wereld"
REGIOS = [BE, NL, VS, VK, EU, AZ]
REGIO_SLUGS = {BE: "vlaanderen", NL: "nederland", VS: "vs", VK: "vk", EU: "europa",
               AZ: "azie"}


def feed(url, regio, naam=None, filter=True):
    """Een feed met zijn regio. Zonder naam maakt readable_feed_name er een
    label van op basis van de sleutel. filter=False voor bronnen die enkel
    over AI schrijven: daar komt alles binnen, ook artikelen zonder trefwoord
    in titel of samenvatting."""
    return {"url": url, "regio": regio, "naam": naam, "filter": filter}


# De RSS- en Atom-feeds. Bij de Nederlandstalige bepaalt de sleutel het label
# op de site: de prefix wordt vertaald via PREFIX_NAMES, de rest wordt het
# sectielabel. De anderstalige feeds krijgen hun naam expliciet mee.
FEEDS = {
    # ---- Vlaanderen en Nederland. Algemene feeds, dus gefilterd op AI.
    "standaard_binnenland": feed("https://www.standaard.be/binnenland/rss/", BE),
    "standaard_buitenland": feed("https://www.standaard.be/buitenland/rss/", BE),
    "standaard_cultuur": feed("https://www.standaard.be/media-en-cultuur/rss/", BE),
    "standaard_economie": feed("https://www.standaard.be/economie/rss/", BE),
    "standaard_sport": feed("https://www.standaard.be/sport/rss/", BE),
    "standaard_biz_mijn_geld": feed("https://www.standaard.be/economie/geld/rss/", BE),
    "standaard_biz_financiele_markten": feed("https://www.standaard.be/economie/beurs/rss/", BE),
    "standaard_opinies": feed("https://www.standaard.be/opinies/rss/", BE),
    "apache_artikels": feed("https://apache.be/feed/artikels", BE),
    "demorgen_in_het_nieuws": feed("https://www.demorgen.be/in-het-nieuws/rss.xml", BE),
    "demorgen_beter_leven": feed("https://www.demorgen.be/beter-leven/rss.xml", BE),
    "demorgen_koken": feed("https://www.demorgen.be/koken-met-de-morgen/rss.xml", BE),
    "demorgen_meningen": feed("https://www.demorgen.be/meningen/rss.xml", BE),
    "demorgen_oorlog_oekraine": feed("https://www.demorgen.be/oorlog-in-oekraine/rss.xml", BE),
    "demorgen_politiek": feed("https://www.demorgen.be/politiek/rss.xml", BE),
    "demorgen_wetenschap": feed("https://www.demorgen.be/tech-wetenschap/rss.xml", BE),
    "demorgen_sport": feed("https://www.demorgen.be/sport/rss.xml", BE),
    "demorgen_luister": feed("https://www.demorgen.be/luister/rss.xml", BE),
    "demorgen_cartoons": feed("https://www.demorgen.be/puzzels-cartoons/rss.xml", BE),
    "demorgen_best_gelezen": feed("https://www.demorgen.be/popular/rss.xml", BE),
    "tijd_nieuws": feed("https://www.tijd.be/rss/nieuws.xml", BE),
    "tijd_ondernemen_ict": feed("https://www.tijd.be/rss/ondernemen_ict.xml", BE),
    "tijd_opinie": feed("https://www.tijd.be/rss/opinie.xml", BE),
    "tijd_cultuur": feed("https://www.tijd.be/rss/cultuur.xml", BE),
    "tijd_politiek": feed("https://www.tijd.be/rss/politiek.xml", BE),
    "tijd_politiek_belgie": feed("https://www.tijd.be/rss/politiek_belgie.xml", BE),
    "tijd_politiek_belgie_brussel": feed("https://www.tijd.be/rss/politiek_belgie_brussel.xml", BE),
    "tijd_politiek_europa": feed("https://www.tijd.be/rss/politiek_europa.xml", BE),
    "tijd_politiek_internationaal": feed("https://www.tijd.be/rss/politiek_internationaal.xml", BE),
    "knack_artikels": feed("https://www.knack.be/feed/", BE),
    "vrt_artikels": feed("https://www.vrt.be/vrtnws/nl.rss.articles.xml", BE),
    "datanews_artikels": feed("https://trends.knack.be/feed/?host=datanews.knack.be", BE),
    "humo_vandaag": feed("https://www.humo.be/vandaag/rss.xml", BE),
    # Nederlandse bronnen. Let op: de Tweakers-feed via feedburner.com is
    # blijven steken in april 2025, deze op tweakers.net zelf is actueel.
    "tweakers_mixed": feed("https://tweakers.net/feeds/mixed.xml", NL),
    "nos_tech": feed("https://feeds.nos.nl/nosnieuwstech", NL),
    "nu_tech": feed("https://www.nu.nl/rss/tech", NL),
    "nrc_artikels": feed("https://www.nrc.nl/rss/", NL),
    "trouw_voorpagina": feed("https://www.trouw.nl/voorpagina/rss.xml", NL),
    "trouw_wetenschap": feed("https://www.trouw.nl/wetenschap/rss.xml", NL),
    "trouw_opinie": feed("https://www.trouw.nl/opinie/rss.xml", NL),
    "volkskrant_tech": feed("https://www.volkskrant.nl/tech/rss.xml", NL),
    "ad_tech": feed("https://www.ad.nl/tech/rss.xml", NL),
    "emerce_artikels": feed("https://www.emerce.nl/rss", NL),
    "bitsoffreedom": feed("https://www.bof.nl/feed/", NL, "Bits of Freedom"),
    "security_artikels": feed("https://www.security.nl/rss/headlines.xml", NL),
    # HLN en Gazet van Antwerpen stonden hier ook, maar zijn bewust weggelaten
    # (zie REMOVED_SOURCES). Let op bij uitbreiden: Nieuwsblad, GVA en HBVL
    # delen dezelfde economieredactie, dus een tweede van die drie geeft alleen
    # maar dezelfde artikelen op een ander domein, en dus dubbele kaarten.
    "businessam_artikels": feed("https://businessam.be/feed/", BE),
    # Techzine.nl bevat exact dezelfde artikelen, eentje volstaat.
    "techzine_artikels": feed("https://www.techzine.be/feed/", BE),

    # ---- VS. Bronnen met (AI) in de naam leveren enkel AI-nieuws en worden
    # niet gefilterd; algemene tech- en nieuwsfeeds wel.
    "techmeme": feed("https://www.techmeme.com/feed.xml", VS, "Techmeme"),
    "verge_ai": feed("https://www.theverge.com/rss/ai-artificial-intelligence/index.xml", VS,
                     "The Verge - AI", filter=False),
    "techcrunch_ai": feed("https://techcrunch.com/category/artificial-intelligence/feed/", VS,
                          "TechCrunch - AI", filter=False),
    "wired_ai": feed("https://www.wired.com/feed/tag/ai/latest/rss", VS, "WIRED - AI", filter=False),
    "arstechnica_ai": feed("https://arstechnica.com/ai/feed/", VS, "Ars Technica - AI", filter=False),
    "mittr_ai": feed("https://www.technologyreview.com/topic/artificial-intelligence/feed", VS,
                     "MIT Technology Review - AI", filter=False),
    "marktechpost": feed("https://www.marktechpost.com/feed/", VS, "Marktechpost", filter=False),
    # Reuters en Axios hebben geen eigen feed; Google News levert er een. De
    # links lopen via news.google.com, dus een samenvatting halen lukt niet.
    "reuters_tech": feed("https://news.google.com/rss/search?q=when:7d+site:reuters.com/technology"
                         "&ceid=US:en&hl=en-US&gl=US", VS, "Reuters - Tech"),
    "axios_ai": feed("https://news.google.com/rss/search?q=when:7d+site:axios.com+intitle:AI"
                     "&hl=en-US&gl=US&ceid=US:en", VS, "Axios - AI", filter=False),
    "theinformation": feed("https://www.theinformation.com/feed", VS, "The Information"),
    "bloomberg_tech": feed("https://www.bloomberg.com/feeds/technology/news.rss", VS,
                           "Bloomberg - Tech"),
    "businessinsider_tech": feed("http://www.techinsider.io/rss", VS, "Business Insider - Tech"),
    "wsj_tech": feed("https://feeds.content.dowjones.io/public/rss/RSSWSJD", VS,
                     "Wall Street Journal - Tech"),
    "nyt_tech": feed("https://rss.nytimes.com/services/xml/rss/nyt/Technology.xml", VS,
                     "New York Times - Tech"),
    "time": feed("https://time.com/feed/", VS, "TIME"),
    "atlantic_tech": feed("https://www.theatlantic.com/feed/channel/technology/", VS,
                          "The Atlantic - Tech"),
    "platformer": feed("https://www.platformer.news/rss/", VS, "Platformer"),
    "404media": feed("https://www.404media.co/rss/", VS, "404 Media"),
    "visualcapitalist_tech": feed("https://www.visualcapitalist.com/category/technology/feed/", VS,
                                  "Visual Capitalist - Tech"),
    "techpolicypress": feed("https://www.techpolicy.press/rss/feed.xml", VS, "Tech Policy Press"),
    # Kritische stemmen
    "garymarcus": feed("https://garymarcus.substack.com/feed", VS, "Gary Marcus", filter=False),
    "bloodinthemachine": feed("https://bloodinthemachine.substack.com/feed", VS,
                              "Blood in the Machine", filter=False),
    "edzitron": feed("https://www.wheresyoured.at/rss/", VS, "Ed Zitron", filter=False),
    "nerdreich": feed("https://www.thenerdreich.com/rss/", VS, "The Nerd Reich"),
    "obsolete": feed("https://garrisonlovely.substack.com/feed", VS, "Obsolete", filter=False),
    "techpocalypse": feed("https://xriskology.substack.com/feed", VS, "Realtime Techpocalypse",
                          filter=False),
    "normaltech": feed("https://aisnakeoil.substack.com/feed", VS, "AI as Normal Technology",
                       filter=False),
    "maiht3k": feed("https://buttondown.com/maiht3k/rss", VS, "Mystery AI Hype Theater 3000",
                    filter=False),
    "cyberneticforests": feed("https://mail.cyberneticforests.com/rss/", VS, "Cybernetic Forests",
                              filter=False),
    "andymasley": feed("https://andymasley.substack.com/feed", VS, "Andy Masley", filter=False),
    # Techniek en modellen
    "latentspace": feed("https://latent.space/feeds/all.xml", VS, "Latent Space", filter=False),
    # Gefilterd: deze feed bevat ook releasenotes van zijn eigen software.
    "simonwillison": feed("https://simonwillison.net/atom/everything/", VS, "Simon Willison"),
    "semianalysis": feed("https://semianalysis.substack.com/feed", VS, "SemiAnalysis", filter=False),
    "burkov": feed("https://aiweekly.substack.com/feed", VS, "Andriy Burkov", filter=False),
    "importai": feed("https://importai.substack.com/feed", VS, "Import AI", filter=False),
    # Onofficiële feed via rsshub; kan zomaar verdwijnen.
    "thebatch": feed("https://rsshub.bestblogs.dev/deeplearning/the-batch", VS, "The Batch",
                     filter=False),
    "interconnects": feed("https://robotic.substack.com/feed", VS, "Interconnects", filter=False),
    "zvi": feed("https://thezvi.substack.com/feed", VS, "Zvi Mowshowitz", filter=False),
    "aisupremacy": feed("https://aisupremacy.substack.com/feed", VS, "AI Supremacy", filter=False),
    "steelsilicon": feed("https://jessleao.substack.com/feed", VS, "Steel & Silicon", filter=False),
    "turingpost": feed("https://rss.beehiiv.com/feeds/UJIoBuf5BX.xml", VS, "Turing Post",
                       filter=False),
    "epoch": feed("https://epoch.ai/atom.xml", VS, "Epoch AI", filter=False),
    "anglesofattack": feed("https://disesdi.substack.com/feed", VS, "Angles of Attack",
                           filter=False),
    # Beleid en samenleving
    "montrealethics": feed("https://aiethics.substack.com/feed", VS, "Montreal AI Ethics Institute",
                           filter=False),
    "alltechishuman": feed("https://alltechishuman.substack.com/feed", VS, "All Tech Is Human"),
    "hyperdimensional": feed("https://hyperdimensional.substack.com/feed", VS, "Hyperdimensional",
                             filter=False),
    # Onderwijs en ideeën
    "oneusefulthing": feed("https://oneusefulthing.substack.com/feed", VS, "One Useful Thing",
                           filter=False),
    "melaniemitchell": feed("https://aiguide.substack.com/feed", VS, "Melanie Mitchell",
                            filter=False),
    "dwarkesh": feed("https://dwarkesh.substack.com/feed", VS, "Dwarkesh Patel", filter=False),
    "joannastern": feed("https://rss.beehiiv.com/feeds/1vJYynypCP.xml", VS, "Joanna Stern"),
    "oldaily": feed("https://www.downes.ca/news/OLDaily.xml", VS, "OLDaily"),
    "feifeili": feed("https://drfeifei.substack.com/feed", VS, "Fei-Fei Li", filter=False),
    "humanplusai": feed("https://nicolleweeks.substack.com/feed", VS, "Human+AI", filter=False),
    "rubenhassid": feed("https://ruben.substack.com/feed", VS, "Ruben Hassid", filter=False),

    # ---- VK
    "guardian_ai": feed("https://www.theguardian.com/technology/artificialintelligenceai/rss", VK,
                        "The Guardian - AI", filter=False),
    "ft_ai": feed("https://www.ft.com/artificial-intelligence?format=rss", VK,
                  "Financial Times - AI", filter=False),
    "bbc_tech": feed("https://feeds.bbci.co.uk/news/technology/rss.xml", VK, "BBC - Tech"),
    "economist_business": feed("https://www.economist.com/business/rss.xml", VK,
                               "The Economist - Business"),
    "transformer": feed("https://transformernews.substack.com/feed", VK, "Transformer",
                        filter=False),
    "exponentialview": feed("https://exponentialview.substack.com/feed", VK, "Exponential View",
                            filter=False),

    # ---- Europa. POLITICO Europe en Rapporteur weigeren automatische lezers
    # (HTTP 403) en staan er daarom niet bij. Heise KI is bewust weggelaten:
    # veel volume, Duitstalig en veel randnieuws.
    "thedecoder": feed("https://the-decoder.com/feed", EU, "The Decoder", filter=False),
    "euronews_next": feed("https://www.euronews.com/rss?level=vertical&name=next", EU,
                          "Euronews Next"),
    "techeu": feed("https://tech.eu/feed", EU, "Tech.eu"),
    "sifted": feed("https://sifted.eu/feed", EU, "Sifted"),
    "eaiforum": feed("https://eaiforum.substack.com/feed", EU, "European AI Forum", filter=False),
    "euaipolicy": feed("https://euaipolicymonitor.substack.com/feed", EU,
                       "EU AI Industrial Policy Monitor", filter=False),
    "luizajarovsky": feed("https://luizasnewsletter.substack.com/feed", EU, "Luiza Jarovsky",
                          filter=False),
    "edri": feed("https://edri.org/feed/", EU, "EDRi"),
    "energyextended": feed("https://paczyzak.substack.com/feed", EU, "Energy, Extended"),

    # ---- Azië en de rest van de wereld
    "restofworld": feed("https://restofworld.org/feed/latest/", AZ, "Rest of World"),
    "foreignaffairs": feed("https://www.foreignaffairs.com/rss.xml", AZ, "Foreign Affairs"),
    "chinai": feed("https://chinai.substack.com/feed", AZ, "ChinAI", filter=False),
    "chinaaibulletin": feed("https://chinaaibulletin.substack.com/feed", AZ, "China AI Bulletin",
                            filter=False),
    "scmp_ai": feed("https://www.scmp.com/rss/324707/feed", AZ, "South China Morning Post - AI",
                    filter=False),
    "nikkei": feed("https://asia.nikkei.com/rss/feed/nar", AZ, "Nikkei Asia"),
    "mattsheehan": feed("https://mattsheehan.substack.com/feed", AZ, "Matt Sheehan", filter=False),
    "xpin": feed("https://xin1386872.substack.com/feed", AZ, "X.PIN"),
    "conversation_ai": feed("https://theconversation.com/topics/artificial-intelligence-ai-90/"
                            "articles.atom", AZ, "The Conversation - AI", filter=False),
}

# Bronnen zonder feed, maar met een gewone webpagina die de artikellijst als
# ingebedde JSON meelevert (Next.js __NEXT_DATA__). Per bron het maximum
# aantal artikelen dat we eruit halen.
TOPIC_PAGES = {
    "vrt_artificiele_intelligentie": (
        "https://www.vrt.be/vrtnws/nl/net-binnen/technologie-en-wetenschap/artificiele-intelligentie/",
        10,
        BE,
    ),
}

USER_AGENT = "Mozilla/5.0 (AI-nieuwsscan)"

# Feeds die vroeger apart bestonden maar dezelfde URL ophaalden. Artikelen uit
# het archief krijgen de overgebleven naam, zodat er geen kaart met drie keer
# dezelfde bron als badge blijft staan.
REPLACED_FEEDS = {
    "De Standaard - Media": "De Standaard - Cultuur",
    "De Standaard - Biz Overzicht": "De Standaard - Economie",
    "De Standaard - Biz Economie": "De Standaard - Economie",
}

PREFIX_NAMES = {
    "standaard_": "De Standaard",
    "tijd_": "De Tijd",
    "demorgen_": "De Morgen",
    "vrt_": "VRT NWS",
    "apache_": "Apache.be",
    "datanews_": "Data News",
    "knack_": "Knack",
    "humo_": "Humo",
    "tweakers_": "Tweakers",
    "nos_": "NOS",
    "nu_": "NU.nl",
    "nrc_": "NRC",
    "trouw_": "Trouw",
    "volkskrant_": "Volkskrant",
    "ad_": "AD",
    "emerce_": "Emerce",
    "security_": "Security.NL",
    "businessam_": "Business AM",
    "techzine_": "Techzine",
}

# Bronnen die niet meer gescand worden. Hun feeds verdwijnen bij het inlezen
# uit het archief, en een artikel dat enkel uit zo'n bron kwam, verdwijnt mee.
REMOVED_SOURCES = {"HLN", "Gazet van Antwerpen"}

AI_KEYWORDS = [
    # Algemene begrippen
    r"\bAI\b",
    r"kunstmatige intelligentie",
    r"artifici[eë]le intelligentie",
    r"machine\s*learning",
    r"deep\s*learning",
    r"generatieve ai",
    r"neuraal netwerk",
    r"algoritm",              # vangt ook algoritmes en algoritmisch
    r"taalmodel",
    r"large language model",
    r"\bllm\b",
    r"\bagi\b",
    r"superintelligen(tie|ce)",
    r"chatbot",

    # Engelse varianten, voor de buitenlandse feeds die wel gefilterd worden.
    # Wat in beide talen hetzelfde is (AI, OpenAI, Nvidia, ...) staat er maar
    # een keer.
    r"artificial intelligence",
    r"algorithm",
    r"\bllms?\b",
    r"language models?",
    r"neural net",
    r"\bagentic\b",
    r"chip ?makers?|chip ?making",
    r"data cent(er|re)s?",
    r"computing power",
    r"facial recognition",
    r"self-driving|driverless|autonomous (vehicle|car|driving)",
    r"robotaxi",
    r"humanoid",

    # Bedrijven en modellen. Specifieke namen, dus nauwelijks valse treffers,
    # en ze vangen artikelen die het woord AI zelf nooit gebruiken.
    r"openai",
    r"ChatGPT",
    r"\bgpt[-\s]?\d",
    r"anthropic",
    r"claude ai",
    r"google gemini",
    r"\bgemini\b",
    r"deepmind",
    r"\bgrok\b",
    r"\bxai\b",
    r"\bmistral\b",
    r"\bllama\b",
    r"perplexity",
    r"midjourney",
    r"\bsora\b",
    r"stable diffusion",
    r"hugging face",
    r"\bcopilot\b",

    # Infrastructuur: de hardware en de datacenters achter AI. Dit is een
    # apart verhaal in het nieuws, vaak zonder dat het woord AI valt.
    r"\bnvidia\b",
    r"\btsmc\b",
    r"\basml\b",
    r"\bamd\b",
    r"halfgeleider",
    r"semiconductor",
    r"chip(fabrikant|maker|sector|reus|industrie|machine|producent|bedrijf|ontwerper|tekort)",
    r"datacenter|datacentrum|datacentra",
    r"\bgpu'?s?\b",
    r"rekenkracht",

    # Toepassingen en gevolgen
    r"deepfake",
    r"gezichtsherkenning",
    r"robot(ica|ics|s)?\b",
    r"zelfrijdend",
]
AI_PATTERN = re.compile("|".join(AI_KEYWORDS), re.IGNORECASE)

# Context-gebonden uitzonderingen voor bekende valse treffers (kunstenaar Ai
# Weiwei, de stad Grok in koppen over sport, enz.).
FALSE_POSITIVE_PATTERNS = [
    re.compile(r"ai\s+weiwei", re.IGNORECASE),
]

TRACKING_PARAMS = {"fbclid", "gclid", "mc_cid", "mc_eid", "igshid", "ref"}


# --------------------------------------------------------------------------
# Filteren
# --------------------------------------------------------------------------

def is_false_positive(text, match):
    for fp in FALSE_POSITIVE_PATTERNS:
        for fp_match in fp.finditer(text):
            if fp_match.start() <= match.start() < fp_match.end():
                return True
    return False


def has_real_ai_match(text):
    for m in AI_PATTERN.finditer(text):
        if not is_false_positive(text, m):
            return True
    return False


def readable_feed_name(key):
    for prefix, nice_name in PREFIX_NAMES.items():
        if key.startswith(prefix):
            rest = key[len(prefix):]
            if rest:
                return f"{nice_name} - {rest.replace('_', ' ').title()}"
            return nice_name
    return key.replace("_", " ").title()


def source_name(feed_name):
    """De koepelbron van een feednaam: 'De Tijd - Opinie' -> 'De Tijd'."""
    return feed_name.split(" - ", 1)[0]


def feed_label(key, info):
    return info.get("naam") or readable_feed_name(key)


# Regio per feednaam, en per koepelbron als vangnet voor oude feednamen uit
# het archief (een sectie die intussen verdwenen is, hoort nog bij dezelfde
# krant).
FEED_REGIO = {feed_label(k, v): v["regio"] for k, v in FEEDS.items()}
FEED_REGIO.update({readable_feed_name(k): v[2] for k, v in TOPIC_PAGES.items()})
BRON_REGIO = {source_name(naam): regio for naam, regio in FEED_REGIO.items()}


def feed_regio(feed_name):
    return FEED_REGIO.get(feed_name) or BRON_REGIO.get(source_name(feed_name))


def article_regios(art):
    """De regio's van een artikel, in de volgorde van REGIOS."""
    gevonden = {feed_regio(f) for f in art["feeds"]}
    return [r for r in REGIOS if r in gevonden]


def canonical_feeds(feeds):
    """Zet oude feednamen om naar de overgebleven naam, laat feeds van
    geschrapte bronnen weg en haalt dubbels weg, met behoud van de volgorde."""
    uit = []
    for feed in feeds:
        naam = REPLACED_FEEDS.get(feed, feed)
        if source_name(naam) in REMOVED_SOURCES:
            continue
        if naam not in uit:
            uit.append(naam)
    return uit


def write_atomic(path, text):
    """Schrijft eerst naar een tijdelijk bestand en wisselt dat dan om. Zo kan
    een onderbroken run het archief of de pagina nooit half overschrijven."""
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def parse_date(value):
    """Leest zowel RFC 822 (RSS) als ISO 8601 (Atom) en geeft een naive
    datetime in lokale tijd terug."""
    if not value:
        return None
    value = value.strip()

    dt = None
    try:
        dt = parsedate_to_datetime(value)
    except (TypeError, ValueError, IndexError):
        dt = None
    if dt is None:
        try:
            dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None

    if dt.tzinfo is not None:
        dt = dt.astimezone().replace(tzinfo=None)
    return dt


def normalize_link(link):
    """Strip tracking-parameters en een afsluitende slash, zodat hetzelfde
    artikel uit twee feeds ook echt als hetzelfde herkend wordt."""
    if not link:
        return ""
    parts = urlsplit(link.strip())
    query = [
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=True)
        if not k.lower().startswith("utm_") and k.lower() not in TRACKING_PARAMS
    ]
    path = parts.path.rstrip("/") or "/"
    return urlunsplit(
        (parts.scheme.lower(), parts.netloc.lower(), path, urlencode(query), "")
    )


def article_key(link, title):
    normalized = normalize_link(link)
    if normalized:
        return normalized
    return "titel::" + re.sub(r"\s+", " ", title.strip().lower())


# --------------------------------------------------------------------------
# Stap 1: feeds ophalen en uitlezen
# --------------------------------------------------------------------------

ATOM_NS = "{http://www.w3.org/2005/Atom}"
RDF_NS = "{http://www.w3.org/1999/02/22-rdf-syntax-ns#}"
RSS1_NS = "{http://purl.org/rss/1.0/}"
DC_NS = "{http://purl.org/dc/elements/1.1/}"

NEXT_DATA_RE = re.compile(
    r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>', re.S
)


class _TagStripper(HTMLParser):
    """Haalt de HTML-tags uit een samenvatting."""

    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)

    def get_text(self):
        return "".join(self.parts)


def strip_html(text):
    if not text:
        return ""
    stripper = _TagStripper()
    stripper.feed(text)
    return unescape(stripper.get_text()).strip()


MAX_DOWNLOAD = 10 * 1024 * 1024  # 10 MB: groter is geen feed of artikel meer


def fetch_url(url, timeout=15, deadline=45):
    """Haalt de ruwe inhoud van een URL op. Herpogingen gebeuren een niveau
    hoger, in fetch_source.

    `timeout` geldt per netwerkbewerking, niet voor de hele download: een
    server die af en toe een paar bytes stuurt, houdt read() anders eindeloos
    bezig. Daarom lezen we in stukken en stoppen we na `deadline` seconden of
    MAX_DOWNLOAD bytes. TimeoutError is een OSError, dus fetch_source probeert
    zo'n bron gewoon opnieuw."""
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    einde = time.monotonic() + deadline
    stukken, grootte = [], 0
    with urllib.request.urlopen(req, timeout=timeout) as response:
        while True:
            if time.monotonic() > einde:
                raise TimeoutError(f"download duurde langer dan {deadline} s")
            stuk = response.read(64 * 1024)
            if not stuk:
                return b"".join(stukken)
            stukken.append(stuk)
            grootte += len(stuk)
            if grootte > MAX_DOWNLOAD:
                raise ValueError(f"antwoord groter dan {MAX_DOWNLOAD // (1024 * 1024)} MB")


def parse_feed(xml_bytes):
    """Zet ruwe XML om naar een lijst artikelen. Ondersteunt RSS 2.0
    (<channel>/<item>) en Atom (<feed>/<entry>)."""
    root = ET.fromstring(xml_bytes)

    if root.tag == f"{ATOM_NS}feed":
        return _parse_atom_entries(root)
    if root.tag == f"{RDF_NS}RDF":
        return _parse_rss1_items(root)

    channel = root.find("channel")
    if channel is None:
        raise ValueError("Geen <channel> of Atom <feed> gevonden, dit lijkt geen geldige feed.")
    return _parse_rss_items(channel)


def _parse_rss_items(channel):
    items = []
    for item in channel.findall("item"):
        items.append(
            {
                "title": item.findtext("title", default="").strip(),
                "link": item.findtext("link", default="").strip(),
                "pub_date": item.findtext("pubDate", default="").strip(),
                "description": strip_html(item.findtext("description", default="")),
                "categories": [c.text for c in item.findall("category") if c.text],
            }
        )
    return items


def _parse_rss1_items(root):
    """RSS 1.0 (RDF), onder meer gebruikt door Nikkei Asia. De items staan
    naast het kanaal, niet erin, en de datum zit in dc:date."""
    items = []
    for item in root.findall(f"{RSS1_NS}item"):
        items.append(
            {
                "title": item.findtext(f"{RSS1_NS}title", default="").strip(),
                "link": item.findtext(f"{RSS1_NS}link", default="").strip(),
                "pub_date": item.findtext(f"{DC_NS}date", default="").strip(),
                "description": strip_html(item.findtext(f"{RSS1_NS}description", default="")),
                "categories": [c.text for c in item.findall(f"{DC_NS}subject") if c.text],
            }
        )
    return items


def _parse_atom_entries(root):
    items = []
    for entry in root.findall(f"{ATOM_NS}entry"):
        link = ""
        for l in entry.findall(f"{ATOM_NS}link"):
            if l.get("rel") == "alternate":
                link = l.get("href", "")
                break
        if not link:
            link = entry.findtext(f"{ATOM_NS}id", default="").strip()

        pub_date = entry.findtext(f"{ATOM_NS}published", default="").strip()
        if not pub_date:
            pub_date = entry.findtext(f"{ATOM_NS}updated", default="").strip()

        items.append(
            {
                "title": entry.findtext(f"{ATOM_NS}title", default="").strip(),
                "link": link,
                "pub_date": pub_date,
                "description": strip_html(entry.findtext(f"{ATOM_NS}summary", default="")),
                "categories": [
                    c.get("term") for c in entry.findall(f"{ATOM_NS}category") if c.get("term")
                ],
            }
        )
    return items


def parse_topic_page(html_bytes, limit=10):
    """Haalt de recentste artikelen uit een VRT NWS-onderwerppagina. Die
    pagina's zijn geen feed, maar bevatten de artikellijst als ingebedde JSON
    (Next.js __NEXT_DATA__)."""
    html = html_bytes.decode("utf-8", errors="replace")
    match = NEXT_DATA_RE.search(html)
    if not match:
        raise ValueError("Geen __NEXT_DATA__ gevonden, de opbouw van de pagina is gewijzigd.")

    data = json.loads(match.group(1))
    compositions = data["props"]["pageProps"]["data"]["compositions"][0]["compositions"]

    items = []
    for comp in compositions:
        if comp.get("type") != "articleTeaser":
            continue

        link = ""
        actions = comp.get("actions") or []
        if actions:
            link = actions[0].get("uri", "")

        pub_date = ""
        timestamp = comp.get("publication", {}).get("timestamp")
        if timestamp:
            pub_date = datetime.fromtimestamp(
                timestamp / 1000, tz=timezone.utc
            ).strftime("%a, %d %b %Y %H:%M:%S GMT")

        tag = comp.get("tag", {}).get("text")

        items.append(
            {
                "title": comp.get("title", {}).get("text", "").strip(),
                "link": link,
                "pub_date": pub_date,
                "description": "",
                "categories": [tag] if tag else [],
            }
        )
        if len(items) >= limit:
            break

    return items


class _IntroParser(HTMLParser):
    """Zoekt op een artikelpagina naar een samenvatting: eerst de meta-tags die
    de krant zelf meegeeft voor sociale media, anders de eerste alinea."""

    META_KEYS = ("og:description", "description", "twitter:description")
    SKIP = ("script", "style", "noscript")

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.metas = {}
        self.first_p = ""
        self._in_p = False
        self._in_skip = 0
        self._buffer = []

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self._in_skip += 1
        elif tag == "meta":
            a = dict(attrs)
            sleutel = (a.get("property") or a.get("name") or "").lower()
            inhoud = (a.get("content") or "").strip()
            if sleutel in self.META_KEYS and inhoud and sleutel not in self.metas:
                self.metas[sleutel] = inhoud
        elif tag == "p" and not self.first_p:
            self._in_p, self._buffer = True, []

    def handle_data(self, data):
        if self._in_p and not self._in_skip:
            self._buffer.append(data)

    def handle_endtag(self, tag):
        if tag in self.SKIP and self._in_skip:
            self._in_skip -= 1
        elif tag == "p" and self._in_p:
            tekst = re.sub(r"\s+", " ", "".join(self._buffer)).strip()
            if len(tekst) >= 60:
                self.first_p = tekst
            self._in_p, self._buffer = False, []

    def get_intro(self):
        for sleutel in self.META_KEYS:
            if self.metas.get(sleutel):
                return self.metas[sleutel]
        return self.first_p


def first_sentences(text, max_len=320):
    """Houdt hele zinnen over tot ongeveer max_len tekens."""
    text = re.sub(r"\s+", " ", unescape(text)).strip()
    text = re.sub(r"^(LIVE|UPDATE)\s+", "", text)
    if len(text) <= max_len:
        return text
    zinnen = re.split(r"(?<=[.!?])\s+", text)
    uit = zinnen[0]
    for zin in zinnen[1:]:
        if len(uit) + 1 + len(zin) > max_len:
            break
        uit += " " + zin
    return uit if len(uit) <= max_len else uit[:max_len].rsplit(" ", 1)[0] + "..."


def fetch_intro(article, retries=2):
    """Haalt de openingszinnen van een artikelpagina. Geeft een lege tekst
    terug als de pagina niets bruikbaars meegeeft, bijvoorbeeld achter een
    betaalmuur."""
    if not article.get("link"):
        return ""
    if urlsplit(article["link"]).netloc.endswith("news.google.com"):
        return ""  # een doorverwijspagina, geen artikel
    for attempt in range(retries + 1):
        try:
            html = fetch_url(article["link"], timeout=20).decode("utf-8", errors="replace")
            parser = _IntroParser()
            parser.feed(html)
            return first_sentences(strip_html(parser.get_intro()))
        except OSError:
            if attempt < retries:
                time.sleep(FETCH_BACKOFF * (2 ** attempt))
        except Exception:
            return ""
    return ""


def fill_missing_intros(articles, workers):
    """Vult ontbrekende samenvattingen aan. Elk artikel wordt hoogstens een
    keer geprobeerd, zodat een pagina zonder samenvatting niet elke run
    opnieuw opgehaald wordt."""
    todo = [
        a for a in articles.values()
        if not a["description"] and not a.get("intro_geprobeerd")
    ]
    if not todo:
        return 0

    print(f"Openingszinnen ophalen voor {len(todo)} artikelen zonder samenvatting...")
    gelukt = 0
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for art, intro in zip(todo, pool.map(fetch_intro, todo)):
            art["intro_geprobeerd"] = True
            if intro:
                art["description"] = intro
                gelukt += 1
            else:
                print(f"  ! geen samenvatting gevonden: {art['title'][:70]}")
    return gelukt


def write_items_file(folder, key, url, items):
    """Bewaart de ruwe artikellijst als tekstbestand, in hetzelfde formaat als
    het oude rss_reader.py. Enkel gebruikt bij --archive."""
    lines = [f"Feed: {url}", f"Aantal artikelen gevonden: {len(items)}", ""]
    if not items:
        lines.append("Geen artikelen gevonden in de feed.")
    for i, item in enumerate(items, start=1):
        lines.append(f"{i}. {item['title']}")
        if item["pub_date"]:
            lines.append(f"   Datum: {item['pub_date']}")
        if item["categories"]:
            lines.append(f"   Categorie: {', '.join(item['categories'])}")
        if item["description"]:
            lines.append(f"   {item['description']}")
        lines.append(f"   Link: {item['link']}")
        lines.append("")
    with open(folder / f"{key}.txt", "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def collect_sources():
    """Alle bronnen, met hoogstens een ingang per URL. Twee feeds met dezelfde
    URL leveren immers hetzelfde artikel op, wat een verzoek verspilt en op de
    pagina meerdere badges voor eenzelfde bron oplevert."""
    sources = []
    gezien = {}
    for key, info in FEEDS.items():
        url = info["url"]
        if url in gezien:
            print(f"  (overgeslagen: {key} haalt dezelfde URL op als {gezien[url]})")
            continue
        gezien[url] = key
        sources.append({"key": key, "url": url, "kind": "feed", "limit": None,
                        "naam": feed_label(key, info), "regio": info["regio"],
                        "filter": info["filter"]})

    for key, (url, limit, regio) in TOPIC_PAGES.items():
        sources.append({"key": key, "url": url, "kind": "page", "limit": limit,
                        "naam": readable_feed_name(key), "regio": regio, "filter": True})
    return sources


def fetch_source(source):
    """Haalt een enkele bron op. Fouten worden niet doorgegooid maar als tekst
    teruggegeven, zodat een kapotte feed de scan niet stopt.

    vrt.be verbreekt de verbinding bij ongeveer vier op de tien verzoeken,
    onmiddellijk en zonder data. Een herpoging lukt meestal wel, dus proberen
    we netwerkfouten meermaals opnieuw met een korte, oplopende wachttijd.
    Parseerfouten hebben geen herpoging nodig: die gaan over de inhoud."""
    last_error = None
    for attempt in range(FETCH_RETRIES + 1):
        try:
            raw = fetch_url(source["url"])
            if source["kind"] == "feed":
                items = parse_feed(raw)
            else:
                items = parse_topic_page(raw, limit=source["limit"])
            return source, items, None, attempt + 1
        except OSError as e:  # URLError, ConnectionReset, timeout
            last_error = f"{type(e).__name__}: {e}"
            if attempt < FETCH_RETRIES:
                time.sleep(FETCH_BACKOFF * (2 ** attempt))
        except Exception as e:  # XML, JSON, HTML: opnieuw proberen helpt niet
            return source, [], f"{type(e).__name__}: {e}", attempt + 1
    return source, [], last_error, FETCH_RETRIES + 1


def fetch_all_sources(workers, archive_dir=None):
    sources = collect_sources()
    results = []
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for source, items, error, attempts in pool.map(fetch_source, sources):
            feed_name = source["naam"]
            extra = f" (na {attempts} pogingen)" if attempts > 1 else ""
            if error:
                print(f"  ! {feed_name}: {error}{extra}", file=sys.stderr)
            else:
                print(f"  - {feed_name}: {len(items)} artikelen{extra}")
                if archive_dir is not None:
                    write_items_file(archive_dir, source["key"], source["url"], items)
            results.append(
                {
                    "name": feed_name,
                    "url": source["url"],
                    "regio": source["regio"],
                    "filter": source["filter"],
                    "count": len(items),
                    "error": error,
                    "items": items,
                }
            )
    results.sort(key=lambda r: r["name"])
    return results


# --------------------------------------------------------------------------
# Bestaande site inlezen
# --------------------------------------------------------------------------

class ExistingPageParser(HTMLParser):
    """Leest artikelen terug uit een eerder gegenereerde pagina, zodat de
    site ook zonder het JSON-bestand kan verderbouwen. Verwacht de kaart-
    structuur van dit script (article.card met h3 > a) of die van
    build_ai_page.py (div.card met h2 > a), telkens met div.meta,
    span.badge en p.desc."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.articles = []
        self._card = None
        self._card_tag = None
        self._depth = 0
        self._collect = None
        self._buffer = []

    @staticmethod
    def _has_class(attrs, name):
        return name in dict(attrs).get("class", "").split()

    def handle_starttag(self, tag, attrs):
        if self._card is None:
            if tag in ("div", "article") and self._has_class(attrs, "card"):
                self._card = {"title": "", "link": "", "date": "", "description": "",
                              "feeds": [], "first_seen": ""}
                self._card_tag = tag
                self._depth = 1
            return

        if tag == self._card_tag:
            self._depth += 1

        if tag == "div" and self._has_class(attrs, "toegevoegd"):
            self._card["first_seen"] = dict(attrs).get("data-scan", "")
        elif tag == "a" and not self._card["link"]:
            self._card["link"] = dict(attrs).get("href", "")
            self._collect, self._buffer = "title", []
        elif tag == "div" and self._has_class(attrs, "meta"):
            self._collect, self._buffer = "date", []
        elif tag == "span" and self._has_class(attrs, "badge"):
            self._collect, self._buffer = "badge", []
        elif tag == "p" and self._has_class(attrs, "desc"):
            self._collect, self._buffer = "description", []

    def handle_data(self, data):
        if self._collect:
            self._buffer.append(data)

    def handle_endtag(self, tag):
        if self._card is None:
            return

        if self._collect:
            text = unescape("".join(self._buffer)).strip()
            if self._collect == "badge":
                if text and text.upper() != "NIEUW" and text not in self._card["feeds"]:
                    self._card["feeds"].append(text)
            else:
                self._card[self._collect] = text
            self._collect, self._buffer = None, []

        if tag == self._card_tag:
            self._depth -= 1
            if self._depth == 0:
                if self._card["title"]:
                    self.articles.append(self._card)
                self._card, self._card_tag = None, None


def load_existing(data_path, html_path):
    """Bestaande artikelen: eerst uit het JSON-bestand, anders gereconstrueerd
    uit de HTML-pagina."""
    data = None
    if data_path.exists():
        rauw = data_path.read_text(encoding="utf-8")
        try:
            data = json.loads(rauw)
        except json.JSONDecodeError as e:
            # Gebeurt als git het archief met conflictmarkeringen heeft
            # samengevoegd: de bot commit dit bestand en jij ook. Doorgaan met
            # de pagina is beter dan de hele run laten mislukken.
            reden = ("het bevat merge-conflictmarkeringen"
                     if "<<<<<<<" in rauw else str(e))
            print(f"! {data_path} is onleesbaar ({reden}).", file=sys.stderr)
            print("  Het archief wordt hersteld uit de bestaande pagina. Artikelen "
                  "die niet meer op de pagina staan, gaan daarbij verloren.",
                  file=sys.stderr)

    if data is not None:
        articles = {}
        for art in data.get("articles", []):
            dt = parse_date(art.get("date"))
            if dt is None:
                continue
            feeds = canonical_feeds(art.get("feeds", []))
            if art.get("feeds") and not feeds:
                continue  # kwam enkel uit een geschrapte bron
            articles[article_key(art.get("link", ""), art.get("title", ""))] = {
                "title": art.get("title", ""),
                "link": art.get("link", ""),
                "description": art.get("description", ""),
                "date": dt,
                "feeds": feeds,
                "first_seen": art.get("first_seen", ""),
                "intro_geprobeerd": art.get("intro_geprobeerd", False),
            }
        feeds = [
            fo for fo in data.get("feeds", [])
            if fo.get("name") not in REPLACED_FEEDS
            and source_name(fo.get("name", "")) not in REMOVED_SOURCES
        ]
        return articles, feeds, "json"

    if html_path.exists():
        parser = ExistingPageParser()
        with open(html_path, encoding="utf-8") as f:
            parser.feed(f.read())
        articles = {}
        for art in parser.articles:
            try:
                dt = datetime.strptime(art["date"], "%d/%m/%Y %H:%M")
            except ValueError:
                continue
            feeds = canonical_feeds(art["feeds"])
            if art["feeds"] and not feeds:
                continue  # kwam enkel uit een geschrapte bron
            articles[article_key(art["link"], art["title"])] = {
                "title": art["title"],
                "link": art["link"],
                "description": art["description"],
                "date": dt,
                "feeds": feeds,
                "first_seen": art["first_seen"],
                "intro_geprobeerd": bool(art["description"]),
            }
        return articles, [], "html"

    return {}, [], "leeg"


def save_data(data_path, articles, feeds_overview):
    payload = {
        "generated": datetime.now().isoformat(timespec="seconds"),
        "feeds": feeds_overview,
        "articles": [
            {
                "title": a["title"],
                "link": a["link"],
                "description": a["description"],
                "date": a["date"].isoformat(timespec="seconds"),
                "feeds": a["feeds"],
                "first_seen": a["first_seen"],
                "intro_geprobeerd": a.get("intro_geprobeerd", False),
            }
            for a in sorted(articles.values(), key=lambda a: a["date"], reverse=True)
        ],
    }
    write_atomic(data_path, json.dumps(payload, ensure_ascii=False, indent=1))


# --------------------------------------------------------------------------
# Stap 2: filteren en samenvoegen
# --------------------------------------------------------------------------

def short_description(text):
    """Sommige feeds (The Batch, Simon Willison, nieuwsbrieven) zetten het hele
    artikel in de samenvatting. Die korten we in tot de eerste zinnen; een
    gewone samenvatting blijft zoals ze is."""
    text = (text or "").strip()
    if len(text) > 500:
        return first_sentences(text, max_len=400)
    return text


def merge_new_articles(existing, feed_results, days):
    """Voegt de AI-artikelen uit de opgehaalde feeds toe aan wat er al is.
    Geeft de lijst met echt nieuwe artikelen terug."""
    cutoff = TODAY - timedelta(days=days)
    horizon = TODAY + timedelta(days=1)
    run_iso = RUN_TIME.isoformat(timespec="minutes")
    added = []

    for result in feed_results:
        feed_name = result["name"]
        for item in result["items"]:
            dt = parse_date(item.get("pub_date"))
            if dt is None or not (cutoff <= dt.date() <= horizon):
                continue

            haystack = f"{item.get('title', '')} {item.get('description', '')}"
            if result.get("filter", True) and not has_real_ai_match(haystack):
                continue

            key = article_key(item.get("link", ""), item.get("title", ""))
            if not key or key == "titel::":
                continue

            if key in existing:
                article = existing[key]
                if feed_name not in article["feeds"]:
                    article["feeds"].append(feed_name)
                if not article["description"] and item.get("description"):
                    article["description"] = short_description(item["description"])
                continue

            article = {
                "title": item.get("title", "").strip(),
                "link": item.get("link", "").strip(),
                "description": short_description(item.get("description", "")),
                "date": dt,
                "feeds": [feed_name],
                "first_seen": run_iso,
                "intro_geprobeerd": False,
            }
            existing[key] = article
            added.append(article)

    return added


# --------------------------------------------------------------------------
# Stap 3: de website bouwen
# --------------------------------------------------------------------------

CSS = """
:root {
    --paars: #5B3A8C;
    --diep: #3A2459;
    --zacht: #9B7DC4;
    --cream: #F5EFE3;
    --inkt: #1F1A2E;
}
* { box-sizing: border-box; }
body {
    background-color: var(--cream);
    color: var(--inkt);
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Inter, Arial, sans-serif;
    margin: 0;
    padding: 0 20px 60px;
    line-height: 1.55;
}
header {
    max-width: 900px;
    margin: 0 auto;
    padding: 44px 0 20px;
    text-align: center;
    border-bottom: 2px solid var(--zacht);
}
header h1 { color: var(--paars); margin: 0 0 8px; font-size: 2rem; }
header .subtitle { color: var(--diep); font-size: 1rem; opacity: 0.85; }
main { max-width: 900px; margin: 0 auto; }
.filters {
    display: flex;
    flex-wrap: wrap;
    gap: 10px;
    margin: 16px 0 8px;
}
.filters input, .filters select {
    flex: 1 1 220px;
    padding: 9px 12px;
    border: 1px solid var(--zacht);
    border-radius: 8px;
    background: #ffffff;
    color: var(--diep);
    font-size: 0.95rem;
    font-family: inherit;
}
.filters input:focus, .filters select:focus {
    outline: 2px solid var(--paars);
    outline-offset: 1px;
}
.tabs {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
    margin: 24px 0 0;
    border-bottom: 2px solid var(--zacht);
}
.tab {
    font: inherit;
    font-size: 0.95rem;
    color: var(--diep);
    background: transparent;
    border: 1px solid transparent;
    border-bottom: none;
    border-radius: 8px 8px 0 0;
    padding: 8px 14px;
    margin-bottom: -2px;
    cursor: pointer;
}
.tab:hover { background: #ffffff; }
.tab.actief {
    background: #ffffff;
    color: var(--paars);
    font-weight: 600;
    border-color: var(--zacht);
    border-bottom: 2px solid #ffffff;
}
.tab .aantal { font-size: 0.75rem; opacity: 0.65; margin-left: 4px; font-weight: 400; }
.tab:focus-visible { outline: 2px solid var(--paars); outline-offset: 1px; }
#teller { font-size: 0.85rem; color: var(--diep); opacity: 0.7; margin-bottom: 8px; }
.daggroep { margin-top: 28px; }
.daggroep > h2 {
    color: var(--paars);
    font-size: 1rem;
    letter-spacing: 0.04em;
    text-transform: uppercase;
    margin: 0 0 4px;
    padding-bottom: 6px;
    border-bottom: 1px solid var(--zacht);
}
.card {
    background: #ffffff;
    border: 1px solid var(--zacht);
    border-radius: 10px;
    padding: 18px 22px;
    margin: 16px 0;
    box-shadow: 0 2px 6px rgba(91, 58, 140, 0.08);
}
.card h3 { margin: 0 0 8px; font-size: 1.15rem; line-height: 1.35; }
.card h3 a { color: var(--paars); text-decoration: none; }
.card h3 a:hover { text-decoration: underline; }
.meta { color: var(--diep); font-size: 0.85rem; opacity: 0.7; margin-bottom: 10px; }
/* Kleurcode voor de leeftijd van een artikel, gezet door het script onderaan
   tegenover het moment waarop iemand de pagina bekijkt. */
.pubdatum { display: inline-block; border-radius: 10px; padding: 1px 9px; }
.meta:has(.pubdatum.vers, .pubdatum.vandaag, .pubdatum.recent) { opacity: 1; }
.pubdatum.vers { background: var(--paars); color: #ffffff; }
.pubdatum.vandaag { background: #7A5BA8; color: #ffffff; }
.pubdatum.recent { background: #E4DAF0; color: var(--diep); }
.pubdatum.ouder { padding-left: 0; }
.legende {
    display: flex;
    flex-wrap: wrap;
    gap: 6px 14px;
    align-items: center;
    font-size: 0.8rem;
    color: var(--diep);
    margin-bottom: 6px;
}
.legende .pubdatum { font-size: 0.75rem; }
.toegevoegd {
    color: var(--diep);
    font-size: 0.75rem;
    opacity: 0.55;
    margin: -6px 0 10px;
}
.badges { margin-bottom: 10px; }
.badge {
    display: inline-block;
    background: var(--zacht);
    color: #ffffff;
    border-radius: 12px;
    padding: 3px 12px;
    font-size: 0.75rem;
    margin: 0 6px 4px 0;
}
.badge.nieuw { background: var(--paars); letter-spacing: 0.06em; }
.desc { color: var(--diep); font-size: 0.95rem; margin: 0; }
.leeg { text-align: center; margin-top: 40px; color: var(--diep); opacity: 0.7; }
section.overview { margin-top: 54px; }
section.overview h2 {
    color: var(--paars);
    border-bottom: 2px solid var(--zacht);
    padding-bottom: 8px;
}
table {
    width: 100%;
    border-collapse: collapse;
    margin-top: 16px;
    background: #ffffff;
    border-radius: 8px;
    overflow: hidden;
}
th, td {
    text-align: left;
    padding: 10px 14px;
    border-bottom: 1px solid #e5ddc8;
    font-size: 0.9rem;
    word-break: break-word;
}
th { background: var(--paars); color: #ffffff; }
td a { color: var(--paars); }
td.fout { color: #7a2f2f; }
footer {
    max-width: 900px;
    margin: 40px auto 0;
    text-align: center;
    font-size: 0.8rem;
    color: var(--diep);
    opacity: 0.6;
}
@media (max-width: 600px) {
    header h1 { font-size: 1.5rem; }
    .card { padding: 16px; }
}
"""

JS = """
(function () {
    var zoek = document.getElementById('zoek');
    var bron = document.getElementById('bron');
    var teller = document.getElementById('teller');
    var kaarten = Array.prototype.slice.call(document.querySelectorAll('.card'));
    var groepen = Array.prototype.slice.call(document.querySelectorAll('.daggroep'));
    var tabs = Array.prototype.slice.call(document.querySelectorAll('.tab'));
    var rijen = Array.prototype.slice.call(document.querySelectorAll('tr[data-regio]'));
    var bronOpties = Array.prototype.slice.call(bron.options, 1);
    var regio = '';

    function inRegio(el) {
        return !regio || el.dataset.regio.indexOf('|' + regio + '|') !== -1;
    }

    function filter() {
        var term = zoek.value.trim().toLowerCase();
        var gekozen = bron.value;
        var zichtbaar = 0, inTab = 0;
        kaarten.forEach(function (kaart) {
            var regioOk = inRegio(kaart);
            if (regioOk) { inTab++; }
            var tekstOk = !term || kaart.dataset.tekst.indexOf(term) !== -1;
            var bronOk = !gekozen || kaart.dataset.bronnen.indexOf('|' + gekozen + '|') !== -1;
            var toon = regioOk && tekstOk && bronOk;
            kaart.hidden = !toon;
            if (toon) { zichtbaar++; }
        });
        groepen.forEach(function (groep) {
            var open = groep.querySelectorAll('.card:not([hidden])').length;
            groep.hidden = open === 0;
        });
        rijen.forEach(function (rij) { rij.hidden = !inRegio(rij); });
        teller.textContent = zichtbaar + ' van ' + inTab + ' artikelen zichtbaar';
    }

    // Het bronfilter toont enkel de bronnen van het gekozen tabblad.
    function vulBronnen() {
        var gekozen = bron.value;
        while (bron.options.length > 1) { bron.remove(1); }
        bronOpties.forEach(function (o) { if (inRegio(o)) { bron.add(o); } });
        bron.value = gekozen;
        if (bron.value !== gekozen) { bron.value = ''; }
    }

    function kiesTab(slug, metHash) {
        var tab = tabs.filter(function (t) { return t.dataset.slug === slug; })[0] || tabs[0];
        regio = tab.dataset.regioNaam;
        tabs.forEach(function (t) {
            var actief = t === tab;
            t.classList.toggle('actief', actief);
            t.setAttribute('aria-selected', actief ? 'true' : 'false');
        });
        if (metHash) {
            history.replaceState(null, '', tab.dataset.slug === 'alles'
                ? location.pathname + location.search : '#' + tab.dataset.slug);
        }
        vulBronnen();
        filter();
    }

    tabs.forEach(function (t) {
        t.addEventListener('click', function () { kiesTab(t.dataset.slug, true); });
    });
    window.addEventListener('hashchange', function () { kiesTab(location.hash.slice(1), false); });
    zoek.addEventListener('input', filter);
    bron.addEventListener('change', filter);
    kiesTab(location.hash.slice(1) || 'alles', false);

    // Kleurcode: hoe lang geleden het artikel gepubliceerd werd, gerekend
    // vanaf nu. De datums staan in Belgische tijd.
    var UUR = 3600 * 1000;
    function kleur() {
        var nu = Date.now();
        document.querySelectorAll('.card .pubdatum').forEach(function (el) {
            var t = new Date(el.dataset.datum).getTime();
            if (isNaN(t)) { return; }
            var oud = nu - t;
            el.classList.remove('vers', 'vandaag', 'recent', 'ouder');
            el.classList.add(oud < 6 * UUR ? 'vers' : oud < 24 * UUR ? 'vandaag'
                : oud < 72 * UUR ? 'recent' : 'ouder');
        });
    }
    kleur();
    setInterval(kleur, 10 * 60 * 1000);
})();
"""

MAANDEN = ["januari", "februari", "maart", "april", "mei", "juni", "juli",
           "augustus", "september", "oktober", "november", "december"]
DAGEN = ["maandag", "dinsdag", "woensdag", "donderdag", "vrijdag", "zaterdag", "zondag"]


def dutch_date(d):
    return f"{DAGEN[d.weekday()]} {d.day} {MAANDEN[d.month - 1]} {d.year}"


def pipes(waarden):
    """'|a|b|': zo zoekt de JavaScript op een hele waarde, niet op een stuk."""
    return "|" + "|".join(w for w in waarden if w) + "|"


def scan_label(first_seen):
    """Tekst voor de regel 'toegevoegd bij de scan van ...'. Sinds eind
    december 2026 staat er een tijdstip in first_seen, daarvoor enkel een dag."""
    if not first_seen:
        return ""
    try:
        moment = datetime.fromisoformat(first_seen)
    except ValueError:
        return ""
    if "T" in first_seen:
        return f"Toegevoegd bij de scan van {moment.strftime('%d/%m/%Y %H:%M')}"
    return f"Toegevoegd bij een scan op {moment.strftime('%d/%m/%Y')}"


def build_html(articles, feeds_overview, new_keys, page_days=PAGE_DAYS):
    """Bouwt de pagina met de artikelen van de voorbije page_days dagen. Het
    archief houdt alles bij, de pagina toont enkel het recente venster."""
    alles = sorted(articles.items(), key=lambda kv: kv[1]["date"], reverse=True)
    vensterstart = TODAY - timedelta(days=page_days)
    sorted_articles = [kv for kv in alles if kv[1]["date"].date() >= vensterstart]

    groups = []
    for key, art in sorted_articles:
        day = art["date"].date()
        if not groups or groups[-1][0] != day:
            groups.append((day, []))
        groups[-1][1].append((key, art))

    bron_regios = {}
    for _, art in sorted_articles:
        for f in art["feeds"]:
            regio = feed_regio(f)
            bron_regios.setdefault(source_name(f), set())
            if regio:
                bron_regios[source_name(f)].add(regio)
    options = "".join(
        f'<option value="{escape(s)}" data-regio="{escape(pipes(bron_regios[s]), quote=True)}">'
        f"{escape(s)}</option>"
        for s in sorted(bron_regios, key=str.lower)
    )

    per_regio = {r: 0 for r in REGIOS}
    for _, art in sorted_articles:
        for r in article_regios(art):
            per_regio[r] += 1
    tabs = [("alles", "", "Alles", len(sorted_articles))] + [
        (REGIO_SLUGS[r], r, r, per_regio[r]) for r in REGIOS
    ]
    tabs_html = "".join(
        f'<button class="tab" type="button" role="tab" data-slug="{slug}" '
        f'data-regio-naam="{escape(waarde, quote=True)}">{escape(label)}'
        f'<span class="aantal">{aantal}</span></button>'
        for slug, waarde, label, aantal in tabs
    )

    groups_html = []
    for day, items in groups:
        cards = []
        for key, art in items:
            badges = "".join(
                f'<span class="badge">{escape(feed)}</span>' for feed in art["feeds"]
            )
            if key in new_keys:
                badges = '<span class="badge nieuw">NIEUW</span>' + badges
            zoektekst = escape(
                f"{art['title']} {art['description']} {' '.join(art['feeds'])}".lower(),
                quote=True,
            )
            bronnen = escape(
                "|" + "|".join(sorted({source_name(f) for f in art["feeds"]} |
                                      set(art["feeds"]))) + "|",
                quote=True,
            )
            link = escape(art["link"]) if art["link"] else "#"
            label = scan_label(art.get("first_seen", ""))
            scan = (
                f'\n                <div class="toegevoegd" data-scan="{escape(art["first_seen"], quote=True)}">'
                f"{escape(label)}</div>"
                if label else ""
            )
            cards.append(f"""
            <article class="card" data-tekst="{zoektekst}" data-bronnen="{bronnen}" data-regio="{escape(pipes(article_regios(art)), quote=True)}">
                <h3><a href="{link}" target="_blank" rel="noopener noreferrer">{escape(art['title'])}</a></h3>
                <div class="meta"><span class="pubdatum" data-datum="{art['date'].isoformat(timespec='minutes')}">{art['date'].strftime('%d/%m/%Y %H:%M')}</span></div>{scan}
                <div class="badges">{badges}</div>
                <p class="desc">{escape(art['description'])}</p>
            </article>""")
        groups_html.append(
            f'\n        <section class="daggroep">\n'
            f'            <h2>{escape(dutch_date(day))}</h2>'
            + "".join(cards)
            + "\n        </section>"
        )

    if sorted_articles:
        oldest = sorted_articles[-1][1]["date"].date()
        newest = sorted_articles[0][1]["date"].date()
        range_text = f"{oldest.strftime('%d/%m/%Y')} tot {newest.strftime('%d/%m/%Y')}"
    else:
        range_text = "nog geen artikelen"

    ouder = len(alles) - len(sorted_articles)
    archief_tekst = f" &middot; {ouder} oudere in het archief" if ouder else ""

    if page_days == 31:
        venster_tekst = "van de voorbije maand"
    elif page_days == 7:
        venster_tekst = "van de voorbije week"
    else:
        venster_tekst = f"van de voorbije {page_days} dagen"

    # De tabel telt enkel de AI-artikelen die uit een feed kwamen, niet alles
    # wat die feed publiceert.
    ai_per_feed = {}
    for _, art in sorted_articles:
        for feed in art["feeds"]:
            ai_per_feed[feed] = ai_per_feed.get(feed, 0) + 1

    # De productiefste feeds bovenaan. Feeds zonder treffers volgen alfabetisch,
    # feeds die niet opgehaald raakten staan onderaan.
    volgorde = {r: i for i, r in enumerate(REGIOS)}
    gesorteerd = sorted(
        feeds_overview,
        key=lambda fo: (
            volgorde.get(fo.get("regio") or feed_regio(fo["name"]), len(REGIOS)),
            -ai_per_feed.get(fo["name"], 0),
            bool(fo.get("error")),
            fo["name"],
        ),
    )

    feed_rows = "".join(
        f"""<tr data-regio="{escape(pipes([fo.get('regio') or feed_regio(fo['name']) or '']), quote=True)}">
                    <td>{escape(fo['name'])}</td>
                    <td>{escape(fo.get('regio') or feed_regio(fo['name']) or '')}</td>
                    <td><a href="{escape(fo['url'])}" target="_blank" rel="noopener noreferrer">{escape(fo['url'])}</a></td>
                    <td{' class="fout"' if fo.get('error') else ''}>{escape(fo['error']) if fo.get('error') else ai_per_feed.get(fo['name'], 0)}</td>
                </tr>"""
        for fo in gesorteerd
    )

    body = "".join(groups_html) if groups_html else (
        '<p class="leeg">Nog geen AI-gerelateerde artikelen gevonden.</p>'
    )

    return (
        "<!DOCTYPE html>\n"
        '<html lang="nl">\n<head>\n'
        '<meta charset="UTF-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1.0">\n'
        "<title>AI in het nieuws</title>\n"
        "<style>" + CSS + "</style>\n"
        "</head>\n<body>\n"
        "<header>\n"
        "    <h1>AI in het nieuws</h1>\n"
        f'    <div class="subtitle">{len(sorted_articles)} artikelen uit {len(bron_regios)} bronnen '
        f"{venster_tekst} &middot; {escape(range_text)}{archief_tekst}</div>\n"
        f'    <div class="subtitle">Laatst bijgewerkt op {dutch_date(TODAY)} '
        f"&middot; {len(new_keys)} nieuw</div>\n"
        "</header>\n<main>\n"
        '    <nav class="tabs" role="tablist" aria-label="Regio">' + tabs_html + "</nav>\n"
        '    <div class="filters">\n'
        '        <input id="zoek" type="search" placeholder="Zoek in titels en samenvattingen">\n'
        '        <select id="bron"><option value="">Alle bronnen</option>' + options + "</select>\n"
        "    </div>\n"
        '    <div class="legende">Gepubliceerd:'
        ' <span class="pubdatum vers">minder dan 6 uur geleden</span>'
        ' <span class="pubdatum vandaag">minder dan 24 uur</span>'
        ' <span class="pubdatum recent">minder dan 3 dagen</span>'
        ' <span class="pubdatum ouder">ouder</span></div>\n'
        '    <div id="teller"></div>\n'
        + body
        + "\n\n    <section class=\"overview\">\n"
        "        <h2>Overzicht van de gescande feeds</h2>\n"
        "        <table>\n"
        "            <thead>\n"
        "                <tr><th>Feed</th><th>Regio</th><th>URL</th><th>AI-artikelen</th></tr>\n"
        "            </thead>\n"
        "            <tbody>\n                " + feed_rows + "\n            </tbody>\n"
        "        </table>\n"
        "    </section>\n"
        "</main>\n"
        f'<footer>Gegenereerd op {TODAY.strftime("%d/%m/%Y")} &middot; Het masker van AI</footer>\n'
        "<script>" + JS + "</script>\n"
        "</body>\n</html>\n"
    )


# --------------------------------------------------------------------------

def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")

    parser = argparse.ArgumentParser(
        description="Scant de nieuwsfeeds, filtert AI-artikelen en bouwt of vult de website aan."
    )
    parser.add_argument("--days", type=int, default=DEFAULT_DAYS,
                        help=f"Hoe ver terug nieuwe artikelen mogen dateren (standaard {DEFAULT_DAYS})")
    parser.add_argument("--out", default=None,
                        help=f"Pad van de HTML-pagina (standaard {DEFAULT_OUT} naast het script)")
    parser.add_argument("--data", default=None,
                        help=f"Pad van het JSON-archief (standaard {DEFAULT_DATA} naast het script)")
    parser.add_argument("--page-days", type=int, default=PAGE_DAYS,
                        help=f"Hoeveel dagen de pagina toont (standaard {PAGE_DAYS}); "
                             "het archief bewaart alles")
    parser.add_argument("--no-intro", action="store_true",
                        help="Haal geen openingszinnen op voor artikelen zonder samenvatting")
    parser.add_argument("--archive", action="store_true",
                        help="Bewaar ook de ruwe feeds als .txt in een map met de datum van vandaag")
    parser.add_argument("--workers", type=int, default=8,
                        help="Aantal feeds dat tegelijk opgehaald wordt (standaard 8)")
    parser.add_argument("--dry-run", action="store_true",
                        help="Toon wat er zou bijkomen, zonder iets weg te schrijven")
    args = parser.parse_args()

    out_path = Path(args.out) if args.out else SCRIPT_DIR / DEFAULT_OUT
    data_path = Path(args.data) if args.data else SCRIPT_DIR / DEFAULT_DATA

    existing, old_feeds, bron = load_existing(data_path, out_path)
    if bron == "json":
        print(f"Bestaand archief: {len(existing)} artikelen uit {data_path}")
    elif bron == "html":
        print(f"Bestaande pagina gevonden: {len(existing)} artikelen hersteld uit {out_path}")
    else:
        print("Nog geen bestaande site, we beginnen van nul.")

    archive_dir = None
    if args.archive and not args.dry_run:
        archive_dir = SCRIPT_DIR / TODAY.isoformat()
        archive_dir.mkdir(parents=True, exist_ok=True)

    print("Feeds ophalen...")
    feed_results = fetch_all_sources(args.workers, archive_dir)

    added = merge_new_articles(existing, feed_results, args.days)
    new_keys = {article_key(a["link"], a["title"]) for a in added}

    feeds_overview = [
        {"name": r["name"], "url": r["url"], "regio": r["regio"], "count": r["count"],
         "error": r["error"]}
        for r in feed_results
    ]
    if not feeds_overview:
        feeds_overview = old_feeds

    print(f"\nNieuwe AI-artikelen: {len(added)}")
    for art in sorted(added, key=lambda a: a["date"], reverse=True):
        print(f"  + [{art['date'].strftime('%d/%m %H:%M')}] {art['title']} ({art['feeds'][0]})")

    if args.dry_run:
        print("\n--dry-run: er is niets weggeschreven.")
        return

    if not args.no_intro:
        aangevuld = fill_missing_intros(existing, args.workers)
        if aangevuld:
            print(f"Samenvattingen aangevuld: {aangevuld}")

    html = build_html(existing, feeds_overview, new_keys, args.page_days)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    write_atomic(out_path, html)
    save_data(data_path, existing, feeds_overview)

    op_pagina = sum(
        1 for a in existing.values()
        if a["date"].date() >= TODAY - timedelta(days=args.page_days)
    )
    print(f"\nWebsite bijgewerkt: {out_path} ({op_pagina} artikelen op de pagina, "
          f"{len(existing)} in het archief)")
    print(f"Archief bijgewerkt: {data_path}")

    problems = [f["name"] for f in feeds_overview if f.get("error")]
    empty = [f["name"] for f in feeds_overview if not f.get("error") and f["count"] == 0]
    if problems:
        print(f"Feeds met een fout: {', '.join(problems)}")
    if empty:
        print(f"Feeds met 0 artikelen: {', '.join(empty)}")


if __name__ == "__main__":
    main()
