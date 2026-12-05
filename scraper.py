"""Kleinanzeigen-Bot: Xbox One S mit Controller, max. 60 EUR, 50 km um Bielefeld ODER Versand.

Ablauf: 2 Suchen -> grob filtern -> Detailseite prüfen -> benachrichtigen -> IDs speichern.
"""
import json
import os
import random
import re
import smtplib
import sys
import time
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from pathlib import Path

import requests
from bs4 import BeautifulSoup

# ---------------------------------------------------------------- Einstellungen
BASE = "https://www.kleinanzeigen.de"
MAX_PRICE = 60
MIN_PRICE = 10            # filtert Platzhalterpreise wie "1 € VB"
RADIUS_KM = 50
MAX_DETAILS_PER_RUN = 10  # schont Kleinanzeigen und senkt das Sperr-Risiko
STATE_FILE = Path(__file__).with_name("seen_ads.json")
DRY_RUN = os.getenv("DRY_RUN") == "1"   # nur anzeigen, nichts senden/speichern

# Filter stehen bei Kleinanzeigen im URL-Pfad. c279 = Konsolen, l1056 = Bielefeld, r50 = Umkreis.
# Du kannst beide Zeilen durch URLs ersetzen, die du im Browser zusammengeklickt hast.
SEARCHES = [
    ("Abholung", f"{BASE}/s-konsolen/bielefeld/preis::{MAX_PRICE}/xbox-one-s/k0c279l1056r{RADIUS_KM}"),
    ("Versand", f"{BASE}/s-konsolen/preis::{MAX_PRICE}/xbox-one-s/k0c279+konsolen.versand_s:ja"),
]

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/141.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "de-DE,de;q=0.9,en;q=0.5",
}


class Blocked(Exception):
    """Kleinanzeigen will gerade keine Anfragen von uns."""


# ---------------------------------------------------------------- Filter
XBOX_ONE_S = re.compile(r"\bx[\s-]?box[\s-]*(one|1)[\s-]*s\b")

# Harmlose Formulierungen, die sonst wie "defekt" aussehen würden
HARMLESS = re.compile(
    r"(nicht|nichts|kein\w*|ohne( jegliche)?)\s+(defekt\w*|kaputt\w*)"
    r"|(bei|im falle eines)\s+defekt\w*")

NEGATIVE = [
    r"\bdefekt", r"\bkaputt", r"\bbastler", r"ersatzteil",
    r"\b(konsole|xbox|gerät|laufwerk|controll?er)\s+(\w+\s+)?(funktioniert|geht|startet)\s+(leider\s+)?nicht",
    r"\bohne\s+(den\s+|einen\s+)?(original\w*\s+)?controll?er(?![\s-]*(drift|problem))",
    r"\bkein(en)?\s+controll?er(?![\s-]*(drift|problem))",
    r"controll?er\s+(ist\s+|sind\s+)?nicht\s+(dabei|enthalten|inklusive|inbegriffen)",
    r"\bnur\s+(die\s+)?(ovp|originalverpackung|verpackung|karton|controll?er)\b",
    r"\bleer(e|er)?[\s-]*(ovp|karton|verpackung)", r"\bleerkarton",
]
TITLE_NEGATIVE = [r"^\s*(ich )?suche\b", r"\bgesuch\b", r"^\s*tausche\b"]
# Titel nennt einen Controller, aber nichts deutet auf eine Konsole hin -> Zubehör
BUNDLE_HINT = r"konsole|\bmit\b|inkl|\bund\b|\bsamt\b|\+|&|,|\d\s?(gb|tb)\b"

# Hinweise, dass wirklich eine Konsole verkauft wird
CONSOLE = [r"konsole", r"\b(500\s?gb|1\s?tb|2\s?tb)\b", r"all[\s-]?digital",
           r"x[\s-]?box[\s-]*(one|1)[\s-]*s\b.{0,40}(mit|inkl|\+|und|&).{0,30}controll?er"]

# Hinweise, dass mindestens ein Controller dabei ist
PAD = r"(original\w*\s+)?(microsoft\s+)?(xbox\s+)?(wireless[\s-]+)?(controll?ern?|gamepads?)"
CONTROLLER = [
    rf"(\bmit|\binkl\.?|\binklusive|\bsamt|\bplus|\bund|\+|&)\s*(einem\s+|ein\s+|zwei\s+|[1-4]\s*x?\s*)?{PAD}",
    rf"(\b[1-4]\s*x?|\bein(en)?|\bzwei|\bdrei)\s+{PAD}",
    r"controll?ern?\s+(ist\s+|sind\s+)?(mit\s+)?(dabei|inklusive|inkl|enthalten|inbegriffen)",
    r"(konsole|netzteil|stromkabel|hdmi[\s-]?kabel)\s*[,\n•*-]+\s*(\d\s*x?\s*)?" + PAD,
]


def matches(patterns, text):
    return any(re.search(p, text) for p in patterns)


def only_accessory(title):
    return bool(re.search(r"controll?er", title)) and not re.search(BUNDLE_HINT, title)


def check_text(title, description):
    """Gibt (True, 'ok') oder (False, Grund) zurück."""
    title = title.lower()
    text = HARMLESS.sub(" ", f"{title}\n{description.lower()}")
    if not XBOX_ONE_S.search(text):
        return False, "keine Xbox One S"
    if matches(TITLE_NEGATIVE, title) or only_accessory(title):
        return False, "Gesuch/Tausch/Zubehör"
    if matches(NEGATIVE, text):
        return False, "Negativ-Keyword"
    if not matches(CONSOLE, text):
        return False, "keine Konsole erkennbar"
    if not matches(CONTROLLER, text):
        return False, "kein Controller erkennbar"
    return True, "ok"


def parse_price(text):
    """'1.200 € VB' -> 1200, 'VB' -> None"""
    m = re.search(r"(\d{1,3}(?:\.\d{3})+|\d+)(?:,\d{2})?\s*€", text or "")
    return int(m.group(1).replace(".", "")) if m else None


# ---------------------------------------------------------------- Laden & Parsen
session = requests.Session()
session.headers.update(HEADERS)


def fetch(url):
    time.sleep(random.uniform(2.0, 5.0))  # höfliche Pause zwischen Anfragen
    r = session.get(url, timeout=20)
    if r.status_code in (403, 429) or "IP-Bereich vorübergehend gesperrt" in r.text:
        raise Blocked(f"HTTP {r.status_code} bei {r.url}")
    r.raise_for_status()
    return r


def text_of(node):
    return node.get_text(" ", strip=True) if node else ""


def parse_search(html):
    soup = BeautifulSoup(html, "html.parser")
    rows = soup.select("#srchrslt-adtable article[data-adid]")
    if not rows:
        if "keine Ergebnisse" in html:
            return []
        # Nie still scheitern: sonst merkst du nicht, dass der Bot blind ist
        raise RuntimeError("Keine Anzeigen gefunden: Layout geändert oder versteckte Sperre")

    ads = []
    for row in rows:
        link = row.select_one("h3 a, h3 span[data-url]")
        if not link:
            continue
        heading = link.find_parent("h3")
        snippet = heading.find_next_sibling("p") if heading else None
        price_node = row.select_one("p.text-title3.font-strong, [class*='price-shipping--price']")
        pin = row.select_one("svg[data-title='locationOutline']")
        location = text_of(pin.parent) if pin else ""
        distance = re.search(r"([\d.,]+)\s*km", location)
        ads.append({
            "id": row["data-adid"],
            "title": text_of(link),
            "snippet": text_of(snippet),
            "price_text": text_of(price_node),
            "price": parse_price(text_of(price_node)),
            "location": location,
            "distance": float(distance.group(1).replace(",", ".")) if distance else None,
            "url": f"{BASE}/s-anzeige/x/{row['data-adid']}",
        })
    if not ads:
        raise RuntimeError("Anzeigen vorhanden, aber kein Titel lesbar: Selektoren prüfen")
    if not any(a["price_text"] for a in ads):
        raise RuntimeError("Kein einziger Preis lesbar: Preis-Selektor prüfen")
    return ads


def offers_shipping(label):
    """Versand nur, wenn die Anzeige ihn ausdrücklich nennt."""
    label = label.lower()
    return "versand" in label and "nur abholung" not in label


def load_detail(ad):
    """Holt die volle Beschreibung. None = Anzeige ist weg."""
    r = fetch(ad["url"])
    # Gelöschte Anzeigen leiten auf eine Übersichtsseite um
    if not r.url.startswith(f"{BASE}/s-anzeige/"):
        return None
    soup = BeautifulSoup(r.text, "html.parser")
    desc = soup.select_one("#viewad-description-text")
    if not desc:
        raise RuntimeError(f"Beschreibung nicht gefunden: {ad['url']}")
    price_text = text_of(soup.select_one("#viewad-price")) or ad["price_text"]
    return {
        **ad,
        "title": ad["title"],
        "description": desc.get_text("\n", strip=True),
        "price_text": price_text,
        "price": parse_price(price_text),
        "shipping": offers_shipping(text_of(
            soup.select_one(".boxedarticle--details--shipping"))),
        "url": r.url,
    }


def price_ok(price):
    return price is not None and MIN_PRICE <= price <= MAX_PRICE


def location_ok(ad):
    """ODER-Bedingung: im Umkreis ODER Versand."""
    local = "Abholung" in ad["sources"] and (ad["distance"] is None or ad["distance"] <= RADIUS_KM)
    # Dem URL-Filter nicht blind trauen: auf der Detailseite nachprüfen
    shipping = ad.get("shipping", "Versand" in ad["sources"])
    return local or shipping


# ---------------------------------------------------------------- Benachrichtigung
def message_for(ad):
    ways = " + ".join(sorted(ad["sources"]))
    return (f"{ad['title']}\n{ad['price_text']} | {ad['location']} | Treffer über: {ways}\n"
            f"{ad['url']}")


def send_ntfy(ad):
    r = requests.post(os.getenv("NTFY_SERVER") or "https://ntfy.sh", timeout=15, json={
        "topic": os.environ["NTFY_TOPIC"],
        "title": f"Xbox One S: {ad['price_text']}",
        "message": message_for(ad),
        "click": ad["url"],
        "priority": 4,
        "tags": ["video_game"],
    })
    r.raise_for_status()


def send_email(ad):
    msg = EmailMessage()
    msg["Subject"] = f"Xbox One S für {ad['price_text']}: {ad['title']}"
    msg["From"] = os.environ["SMTP_USER"]
    msg["To"] = os.environ["EMAIL_TO"]
    msg.set_content(message_for(ad) + "\n\n" + ad["description"][:1500])
    host = os.getenv("SMTP_HOST") or "smtp.gmail.com"
    port = int(os.getenv("SMTP_PORT") or 465)
    cls = smtplib.SMTP_SSL if port == 465 else smtplib.SMTP
    with cls(host, port, timeout=20) as smtp:
        if port != 465:
            smtp.starttls()
        smtp.login(os.environ["SMTP_USER"], os.environ["SMTP_PASSWORD"])
        smtp.send_message(msg)


CHANNELS = {"ntfy": send_ntfy, "email": send_email}


def notify(ad, entry, state):
    """Sendet nur über Kanäle, die noch nicht geklappt haben."""
    ok = True
    for name, send in CHANNELS.items():
        if name in entry["sent"]:
            continue
        try:
            send(ad)
            entry["sent"].append(name)
            save_state(state)
        except Exception as e:
            # Nur den Fehlertyp loggen, damit nichts Geheimes im Log landet
            print(f"FEHLER {name}: {type(e).__name__}")
            ok = False
    return ok


# ---------------------------------------------------------------- Speicher
def load_state():
    if STATE_FILE.exists():
        # Kaputte Datei = Abbruch, sonst käme alles doppelt
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    return {"ads": {}, "blocked_until": None}


def save_state(state):
    if DRY_RUN:
        return
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=1, ensure_ascii=False, sort_keys=True), encoding="utf-8")
    tmp.replace(STATE_FILE)


# ---------------------------------------------------------------- Hauptprogramm
def collect():
    found = {}
    for source, url in SEARCHES:
        ads = parse_search(fetch(url).text)
        print(f"Suche {source}: {len(ads)} Anzeigen")
        for ad in ads:
            found.setdefault(ad["id"], {**ad, "sources": set()})["sources"].add(source)
    return list(found.values())


def process(state):
    failed = False
    details = 0
    for ad in collect():
        entry = state["ads"].get(ad["id"])
        if entry:
            done = entry["status"] == "match" and len(entry["sent"]) == len(CHANNELS)
            rejected = entry["status"] == "rejected" and entry["price"] == ad["price"]
            if done or rejected:
                continue

        # Billige Vorfilter, bevor wir die Detailseite laden
        title = ad["title"].lower()
        if not price_ok(ad["price"]) or not location_ok(ad):
            continue
        if matches(TITLE_NEGATIVE, title) or matches(NEGATIVE, HARMLESS.sub(" ", title)):
            continue

        if details >= MAX_DETAILS_PER_RUN:
            break  # der Rest kommt im nächsten Lauf dran
        details += 1
        try:
            full = load_detail(ad)
        except (requests.RequestException, RuntimeError) as e:
            print(f"{ad['id']}: Detailseite nicht lesbar ({e})")
            failed = True
            continue
        if full is None:
            continue

        good, reason = check_text(full["title"], full["description"])
        if good and not (price_ok(full["price"]) and location_ok(full)):
            good, reason = False, "Preis/Versand passt nicht"
        print(f"{ad['id']} | {full['price_text']} | {reason} | {full['title']}")

        if not good:
            # ad["price"] merken: ändert sich der Preis, wird neu geprüft
            state["ads"][ad["id"]] = {"status": "rejected", "price": ad["price"], "sent": []}
            save_state(state)
            continue

        entry = state["ads"].get(ad["id"])
        if not entry or entry["status"] != "match":
            entry = {"status": "match", "price": full["price"], "sent": []}
            state["ads"][ad["id"]] = entry
        if DRY_RUN:
            print("TREFFER (Testlauf):\n" + message_for(full))
        elif not notify(full, entry, state):
            failed = True
    return failed


def main():
    if not DRY_RUN:
        needed = ["NTFY_TOPIC", "SMTP_USER", "SMTP_PASSWORD", "EMAIL_TO"]
        missing = [n for n in needed if not os.getenv(n)]
        if missing:
            sys.exit(f"Fehlende Secrets: {', '.join(missing)}")

    state = load_state()
    now = datetime.now(timezone.utc)
    if state["blocked_until"] and now < datetime.fromisoformat(state["blocked_until"]):
        print(f"Pause nach Sperre bis {state['blocked_until']}")
        return

    try:
        failed = process(state)
        state["blocked_until"] = None
    except Blocked as e:
        # Nicht weiter anklopfen: 2 Stunden Pause
        state["blocked_until"] = (now + timedelta(hours=2)).isoformat(timespec="seconds")
        save_state(state)
        sys.exit(f"BLOCKIERT: {e}")
    save_state(state)
    if failed:
        sys.exit("Mindestens ein Fehler in diesem Lauf, siehe Log oben")


if __name__ == "__main__":
    main()
