import json
import os
import re
import time
from datetime import datetime, timezone
from html import unescape

import feedparser
import requests
from bs4 import BeautifulSoup
from google import genai
from google.genai import types

# --- CONFIGURAZIONE FONTI RSS ---
FEEDS = {
    "mondo": [
        ("Il Post", "https://www.ilpost.it/feed/"),
        ("ANSA", "https://www.ansa.it/sito/ansait_rss.xml"),
        ("ANSA Mondo", "https://www.ansa.it/sito/notizie/mondo/mondo_rss.xml"),
        ("BBC World", "https://feeds.bbci.co.uk/news/world/rss.xml"),
    ],
    "tech": [
        ("The Verge", "https://www.theverge.com/rss/index.xml"),
        ("Ars Technica", "https://feeds.arstechnica.com/arstechnica/index"),
        ("DDay.it", "https://www.dday.it/rss"),
        ("HDblog", "https://www.hdblog.it/rss/"),
    ],
    "finanza": [
        ("Il Sole 24 Ore", "https://www.ilsole24ore.com/rss/finanza.xml"),
        ("ANSA Economia", "https://www.ansa.it/sito/notizie/economia/economia_rss.xml"),
        ("CNBC Finance", "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=10000664"),
        ("Yahoo Finance", "https://finance.yahoo.com/news/rssindex"),
    ],
    "sport": [
        ("OA Sport", "https://www.oasport.it/feed/"),
        ("ANSA Sport", "https://www.ansa.it/sito/notizie/sport/sport_rss.xml"),
        ("Sky Sport", "https://sport.sky.it/rss/sport_home.xml"),
        ("Gazzetta Calcio", "https://www.gazzetta.it/dynamic-feed/rss/section/Calcio.xml"),
    ],
    "basket": [
        ("Sportando", "https://sportando.basketball/feed/"),
        ("PianetaBasket", "https://www.pianetabasket.com/rss/"),
        ("ESPN NBA", "https://www.espn.com/espn/rss/nba/news"),
        ("NBAPassion", "https://www.nbapassion.com/feed/"),
    ],
    "juventus": [
        ("TuttoJuve", "https://www.tuttojuve.com/rss/"),
        ("JuventusNews24", "https://www.juventusnews24.com/feed/"),
        ("IlBianconero", "https://www.ilbianconero.com/rss"),
    ],
    "fantacalcio": [
        ("SOS Fanta", "https://www.sosfanta.com/feed/"),
        ("FantaMaster", "https://www.fantamaster.it/feed/"),
        ("TuttoMercatoWeb", "https://www.tuttomercatoweb.com/rss/"),
        ("Calciomercato.com", "https://www.calciomercato.com/feed"),
    ],
    "stampa3d": [
        ("All3DP", "https://all3dp.com/feed/"),
        ("Hackaday", "https://hackaday.com/blog/feed/"),
        ("r/3Dprinting", "https://www.reddit.com/r/3Dprinting/hot/.rss?limit=10"),
        ("r/BambuLab", "https://www.reddit.com/r/BambuLab/hot/.rss?limit=10"),
        ("r/functionalprint", "https://www.reddit.com/r/functionalprint/hot/.rss?limit=8"),
    ],
    "videogiochi": [
        ("Multiplayer.it", "https://multiplayer.it/feed/rss/notizie/"),
        ("IGN Italia", "https://it.ign.com/feed.xml"),
        ("Everyeye", "https://www.everyeye.it/feed/feed_notizie_videogiochi.asp"),
        ("Eurogamer.it", "https://www.eurogamer.it/feed"),
    ],
    "film": [
        ("ANSA Cinema", "https://www.ansa.it/sito/notizie/cultura/cinema/cinema_rss.xml"),
        ("Variety Film", "https://variety.com/v/film/feed/"),
        ("Collider", "https://collider.com/feed/"),
        ("Cinematografo", "https://www.cinematografo.it/feed"),
    ],
    "serietv": [
        ("Movieplayer TV", "https://movieplayer.it/rss/news/tv/"),
        ("ComingSoon Serie TV", "https://www.comingsoon.it/rss/serietv/"),
        ("SerialMinds", "https://www.serialminds.com/feed/"),
    ],
}

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
}


def clean_html(raw_html: str) -> str:
    if not raw_html:
        return ""
    text = BeautifulSoup(raw_html, "html.parser").get_text(" ", strip=True)
    text = unescape(text)
    return re.sub(r"\s+", " ", text)[:260]


def extract_rss_image(entry) -> str | None:
    if "media_content" in entry and entry.media_content:
        for media in entry.media_content:
            url = media.get("url")
            if url and url.startswith("http"):
                return url

    if "media_thumbnail" in entry and entry.media_thumbnail:
        url = entry.media_thumbnail[0].get("url")
        if url and url.startswith("http"):
            return url

    if "enclosures" in entry and entry.enclosures:
        for enc in entry.enclosures:
            if enc.get("type", "").startswith("image") and enc.get("href"):
                return enc["href"]

    summary_html = entry.get("summary", "") or entry.get("description", "") or ""
    if "<img" in summary_html:
        soup = BeautifulSoup(summary_html, "html.parser")
        img = soup.find("img")
        if img and img.get("src", "").startswith("http"):
            return img["src"]

    return None


def fetch_og_image(url: str) -> str | None:
    if "reddit.com" in url:
        return None
    try:
        resp = requests.get(url, headers=HEADERS, timeout=5)
        if resp.status_code != 200:
            return None
        soup = BeautifulSoup(resp.text, "html.parser")
        for attr in ({"property": "og:image"}, {"name": "twitter:image"}):
            tag = soup.find("meta", attrs=attr)
            if tag and tag.get("content", "").startswith("http"):
                return tag["content"]
    except Exception:
        pass
    return None


def collect_articles(max_per_feed: int = 10) -> dict[int, dict]:
    articles = {}
    seen_urls = set()
    current_id = 1

    for category, sources in FEEDS.items():
        for source_name, feed_url in sources:
            try:
                resp = requests.get(feed_url, headers=HEADERS, timeout=10)
                parsed = feedparser.parse(resp.content)
                for entry in parsed.entries[:max_per_feed]:
                    title = clean_html(entry.get("title", ""))
                    link = entry.get("link", "").strip()
                    if not title or not link or link in seen_urls:
                        continue
                    seen_urls.add(link)

                    articles[current_id] = {
                        "id": current_id,
                        "category_hint": category,
                        "source": source_name,
                        "title": title,
                        "snippet": clean_html(entry.get("summary", "") or entry.get("description", "")),
                        "url": link,
                        "published": entry.get("published", "")[:25],
                        "image": extract_rss_image(entry),
                    }
                    current_id += 1
            except Exception as e:
                print(f"[WARN] Errore feed {source_name} ({feed_url}): {e}")

    print(f"Raccolti {len(articles)} articoli totali.")
    return articles


def curate_with_gemini(articles: dict[int, dict]) -> dict:
    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        raise RuntimeError("Variabile d'ambiente GEMINI_API_KEY mancante.")

    client = genai.Client(api_key=api_key)

    # Prende gli articoli a turno da ogni fonte (round-robin) fino a 14 per categoria
    by_cat_src = {}
    for a in articles.values():
        by_cat_src.setdefault(a["category_hint"], {}).setdefault(a["source"], []).append(a)

    compact_list = []
    for cat, src_map in by_cat_src.items():
        picked = 0
        idx = 0
        sources_lists = list(src_map.values())
        while picked < 14:
            added_this_round = False
            for lst in sources_lists:
                if idx < len(lst) and picked < 14:
                    a = lst[idx]
                    compact_list.append({
                        "id": a["id"],
                        "cat": cat,
                        "src": a["source"],
                        "title": a["title"],
                        "snippet": a["snippet"][:160],
                    })
                    picked += 1
                    added_this_round = True
            if not added_this_round:
                break
            idx += 1

    prompt = f"""
Sei il caporedattore di un quotidiano tech/generale personalizzato in ITALIANO.
Ti passo una lista di articoli raccolti oggi da vari feed RSS (alcuni in inglese, alcuni in italiano).

IL TUO COMPITO:
1. TRADUCI in italiano naturale tutti i titoli e i riassunti degli articoli in inglese.
2. EVITA DOPPIONI: se più fonti parlano dello stesso evento, scegli solo l'articolo migliore.
3. "daily_summary":
   - Scrivi un breve briefing discorsivo di 3-4 frasi (leggibile in 30 secondi) in italiano naturale che riassuma i 3-4 fatti più importanti della giornata tra mondo, tech, finanza e sport.
4. LIVELLO 1 ("breaking"):
   - Inserisci una notizia in "breaking" SOLO se è avvenuto un evento di portata storica, mondiale o straordinaria (es. morte di un leader mondiale o del Papa, crisi geopolitica grave, crollo storico dei mercati, disastro gravissimo).
   - Nei giorni normali "breaking" DEVE essere null.
5. LIVELLO 2 ("top_stories"):
   - Scegli esattamente 4 notizie principali della giornata, diverse da "breaking".
6. LIVELLO 3 ("sections"):
   - Per ciascuna delle 11 categorie esatte: "mondo", "tech", "finanza", "sport", "basket", "juventus", "fantacalcio", "stampa3d", "videogiochi", "film", "serietv", scegli le 3 o 4 notizie più interessanti (senza ripetere quelle di "breaking" o "top_stories").
   - Per "sport", assegna "tag" tra: "CALCIO", "TENNIS", "MOTORI", "ALTRO".
   - Per "basket", assegna "tag" tra: "NBA", "SERIE A", "EUROLEGA", "ALTRO".
   - Per "fantacalcio", assegna "tag" tra: "INFORTUNI", "PROBABILI", "SQUALIFICATI", "CONSIGLI", "MERCATO".
   - Per tutte le altre categorie, imposta "tag": null.

Per OGNI notizia selezionata restituisci:
- "id": ID numerico esatto preso dalla lista (NON inventare ID)
- "title": titolo pulito in italiano
- "summary": riassunto fattuale di 2 righe in italiano
- "bullets": lista di esattamente 3 punti chiave brevi in italiano
- "category": una tra ["mondo", "tech", "finanza", "sport", "basket", "juventus", "fantacalcio", "stampa3d", "videogiochi", "film", "serietv"]
- "tag": stringa (solo per sport/basket/fantacalcio) oppure null

Restituisci ESCLUSIVAMENTE un JSON valido con questa struttura:
{{
  "daily_summary": "Testo di 3-4 frasi in italiano...",
  "breaking": null oppure {{ "id": 1, "title": "...", "summary": "...", "bullets": ["...", "...", "..."], "category": "mondo", "tag": null }},
  "top_stories": [ ...4 oggetti... ],
  "sections": {{
    "mondo": [ ... ],
    "tech": [ ... ],
    "finanza": [ ... ],
    "sport": [ ... ],
    "basket": [ ... ],
    "juventus": [ ... ],
    "fantacalcio": [ ... ],
    "stampa3d": [ ... ],
    "videogiochi": [ ... ],
    "film": [ ... ],
    "serietv": [ ... ]
  }}
}}

LISTA ARTICOLI:
{json.dumps(compact_list, ensure_ascii=False)}
"""

    for attempt in range(1, 4):
        try:
            response = client.models.generate_content(
                model="gemini-3.5-flash-lite",
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    temperature=0.2,
                ),
            )
            return json.loads(response.text)
        except Exception as e:
            print(f"[WARN] Tentativo {attempt}/3 fallito: {e}")
            if attempt < 3:
                time.sleep(20)

    # FALLBACK SENZA AI
    print("[WARN] Gemini non disponibile: attivo modalità fallback RSS.")
    top_stories = []
    used = set()
    for cat in ("mondo", "tech", "finanza", "sport"):
        for a in articles.values():
            if a["category_hint"] == cat and a["id"] not in used:
                top_stories.append({"id": a["id"]})
                used.add(a["id"])
                break

    sections = {}
    for cat in FEEDS.keys():
        sections[cat] = []
        for a in articles.values():
            if a["category_hint"] == cat and a["id"] not in used:
                sections[cat].append({"id": a["id"]})
                used.add(a["id"])
                if len(sections[cat]) >= 4:
                    break

    return {"daily_summary": None, "breaking": None, "top_stories": top_stories, "sections": sections}


def enrich_item(ai_item: dict | None, articles: dict[int, dict], used_ids: set[int]) -> dict | None:
    if not ai_item:
        return None

    orig = articles.get(ai_item.get("id"))
    if not orig:
        return None

    used_ids.add(orig["id"])
    image_url = orig["image"] or fetch_og_image(orig["url"])

    return {
        "id": orig["id"],
        "title": ai_item.get("title", orig["title"]),
        "summary": ai_item.get("summary", orig["snippet"]),
        "bullets": ai_item.get("bullets", []),
        "category": ai_item.get("category", orig["category_hint"]),
        "tag": ai_item.get("tag"),
        "source": orig["source"],
        "url": orig["url"],
        "published": orig["published"],
        "image": image_url,
    }


def main():
    articles = collect_articles(max_per_feed=10)
    if not articles:
        raise RuntimeError("Nessun articolo raccolto dai feed RSS.")

    curated = curate_with_gemini(articles)
    used_ids: set[int] = set()

    final_data = {
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "daily_summary": curated.get("daily_summary"),
        "breaking": enrich_item(curated.get("breaking"), articles, used_ids),
        "top_stories": [
            item for item in (enrich_item(x, articles, used_ids) for x in curated.get("top_stories", []))
            if item
        ],
        "sections": {},
        "flash": {},
    }

    for cat in FEEDS.keys():
        raw_list = curated.get("sections", {}).get(cat, [])
        final_data["sections"][cat] = [
            item for item in (enrich_item(x, articles, used_ids) for x in raw_list)
            if item
        ]

        flash_items = []
        for a in articles.values():
            if a["category_hint"] == cat and a["id"] not in used_ids:
                flash_items.append({
                    "id": a["id"],
                    "title": a["title"],
                    "summary": a["snippet"],
                    "category": cat,
                    "source": a["source"],
                    "url": a["url"],
                    "published": a["published"],
                    "image": a["image"],
                })
                if len(flash_items) >= 18:
                    break
        final_data["flash"][cat] = flash_items

    with open("news_data.json", "w", encoding="utf-8") as f:
        json.dump(final_data, f, ensure_ascii=False, indent=2)

    print("news_data.json generato con successo!")


if __name__ == "__main__":
    main()
