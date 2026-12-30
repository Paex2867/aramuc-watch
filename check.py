"""Prüft aramuc.de auf Änderungen rund um die Anmeldung und meldet sie per ntfy."""
import json
import os
import re
import sys
import time
from pathlib import Path
from urllib.parse import urldefrag, urljoin, urlparse
from urllib.robotparser import RobotFileParser

import requests
from bs4 import BeautifulSoup

START = [
    "https://aramuc.de/anmeldung-winter-brevetserie",
    "https://aramuc.de/",
]
STATE = Path("state.json")
AGENT = "brevet-watcher/1.0 (privat, 1x pro Stunde)"
KEYWORDS = re.compile(r"anmeld|ausgebucht|warteliste", re.I)
SKIP = re.compile(r"\.(pdf|jpe?g|png|gif|gpx|zip|docx?|xlsx?)$|^/(user|search)", re.I)
MAX_PAGES = 200

session = requests.Session()
session.headers["User-Agent"] = AGENT


def load_robots():
    robots = RobotFileParser()
    r = session.get("https://aramuc.de/robots.txt", timeout=30)
    robots.parse(r.text.splitlines() if r.ok else [])
    return robots


def fingerprint(soup):
    """Alles, was auf eine offene oder geschlossene Anmeldung hindeutet."""
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()
    found = set()
    for text in soup.stripped_strings:
        if KEYWORDS.search(text):
            found.add("Text: " + " ".join(text.split()))
    # Formularfelder: z. B. neue Checkboxen in der Brevet-Tabelle
    for el in soup.select("form input, form button"):
        kind = el.get("type", "button")
        if kind == "hidden":
            continue
        disabled = " (deaktiviert)" if el.has_attr("disabled") else ""
        found.add(f"Feld: {kind} {el.get('name', '')}{disabled}")
    return sorted(found)


def crawl():
    robots = load_robots()
    delay = robots.crawl_delay(AGENT) or 2
    queue, seen, pages = list(START), set(START), {}

    while queue and len(pages) < MAX_PAGES:
        url = queue.pop(0)
        if not robots.can_fetch(AGENT, url):
            continue
        try:
            r = session.get(url, timeout=30)
            r.raise_for_status()
        except requests.RequestException as error:
            print(f"Fehler bei {url}: {error}")
            if url == START[0]:
                sys.exit("Anmeldeseite nicht erreichbar")
            continue
        finally:
            time.sleep(delay)

        if "text/html" not in r.headers.get("Content-Type", ""):
            continue
        soup = BeautifulSoup(r.content, "html.parser")

        for a in soup.find_all("a", href=True):
            link = urldefrag(urljoin(r.url, a["href"]))[0]
            p = urlparse(link)
            if (p.scheme == "https" and p.netloc == "aramuc.de" and not p.query
                    and not SKIP.search(p.path) and link not in seen):
                seen.add(link)
                queue.append(link)

        pages[url] = fingerprint(soup)

    print(f"{len(pages)} Seiten geprüft")
    return pages


def notify(message, url=START[0]):
    topic = os.environ["NTFY_TOPIC"]
    requests.post(
        f"https://ntfy.sh/{topic}",
        data=message[:3500].encode("utf-8"),
        headers={"Title": "ARA Muenchen", "Priority": "high", "Click": url},
        timeout=30,
    ).raise_for_status()


def main():
    old = json.loads(STATE.read_text("utf-8")) if STATE.exists() else None
    new = crawl()

    if old is None:
        notify("Überwachung läuft. Ausgangsstand gespeichert.")
    else:
        changes, first_url = [], None
        for url, items in new.items():
            added = sorted(set(items) - set(old.get(url, [])))
            removed = sorted(set(old.get(url, [])) - set(items))
            # Neue Seiten ohne Anmeldebezug im Text ignorieren
            if url not in old and not any(i.startswith("Text:") for i in added):
                continue
            if added or removed:
                first_url = first_url or url
                lines = [f"+ {i}" for i in added] + [f"- {i}" for i in removed]
                changes.append(url + "\n" + "\n".join(lines))
        if changes:
            notify("\n\n".join(changes), first_url)
            print("\n\n".join(changes))
        new = {**old, **new}  # bei Ladefehlern alten Stand behalten

    STATE.write_text(json.dumps(new, ensure_ascii=False, indent=1, sort_keys=True), "utf-8")


if __name__ == "__main__":
    main()
