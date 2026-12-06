"""
Fetch recent news headlines for the stocks in holdings.csv (-> news.json) and on the
watchlist (-> watchlist_news.json).

Uses only the Python standard library. Headlines come from Google News RSS search,
one search per company. Only headline, source, time and link are stored.

Run locally:   python fetch_news.py
On GitHub:     run automatically by .github/workflows/update-news.yml
"""

import csv
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

HOLDINGS_FILE = "holdings.csv"
OUTPUT_FILE = "news.json"
WATCHLIST_FILE = "watchlist.json"
WATCHLIST_OUTPUT_FILE = "watchlist_news.json"

MAX_ITEMS_PER_STOCK = 8
MAX_AGE_DAYS = 14

# Search text per ticker. Quotes = exact phrase. Short or common names
# (SATS, Atea, Nelly) get extra words so we don't pick up unrelated news.
# Stocks not listed here are searched by their name in quotes.
NEWS_QUERIES = {
    "SATS.OL": '"SATS ASA" OR "Sats-aksjen" OR "treningskjeden Sats"',
    "ATEA.OL": '"Atea ASA" OR "Atea-aksjen" OR "IT-selskapet Atea"',
    "SMOP.OL": '"Smartoptics"',
    "PROT.OL": '"Protector Forsikring"',
    "DFENS.OL": '"Fjord Defence"',
    "NAS.OL": '"Norwegian Air" OR "Norwegian-aksjen"',
    "NOVO-B.CO": '"Novo Nordisk"',
    "NELLY.ST": '"Nelly Group" OR "Nelly.com"',
    "ATIC.ST": '"Actic Group" OR "Actic aktie"',
    "ASMDEE-B.ST": '"Asmodee"',
    "STRO.OL": '"StrongPoint"',
    "SCATC.OL": '"Scatec"',
    "VAR.OL": '"Vår Energi"',
}

# Which Google News edition to search, based on the ticker's exchange suffix
EDITIONS = {
    ".OL": {"hl": "no", "gl": "NO", "ceid": "NO:no"},
    ".ST": {"hl": "sv", "gl": "SE", "ceid": "SE:sv"},
    ".CO": {"hl": "da", "gl": "DK", "ceid": "DK:da"},
}
DEFAULT_EDITION = {"hl": "en", "gl": "US", "ceid": "US:en"}

RSS_URL = "https://news.google.com/rss/search?"
HEADERS = {"User-Agent": "Mozilla/5.0 (portfolio-tracker)"}


def read_holdings(path):
    """Stock rows from holdings.csv (the cash line, ticker CASH, has no news)."""
    with open(path, encoding="utf-8") as f:
        return [row for row in csv.DictReader(f) if row["ticker"] != "CASH"]


def edition_for(ticker):
    for suffix, edition in EDITIONS.items():
        if ticker.endswith(suffix):
            return edition
    return DEFAULT_EDITION


# legal endings that make searches too narrow ("Kongsberg Gruppen ASA" -> "Kongsberg Gruppen")
LEGAL_ENDINGS = [" ASA", " AB (publ)", " (publ)", " AB", " A/S", " Oyj", " Ltd", " Limited", " Inc.", " Inc", " plc", " SA", " AG", " N.V."]


def search_name(name):
    for ending in LEGAL_ENDINGS:
        if name.endswith(ending):
            return name[: -len(ending)].strip()
    return name


def build_url(ticker, name):
    query = NEWS_QUERIES.get(ticker, f'"{search_name(name)}"')
    params = {"q": f"{query} when:{MAX_AGE_DAYS}d", **edition_for(ticker)}
    return RSS_URL + urllib.parse.urlencode(params)


def parse_rss(xml_bytes):
    """Turn a Google News RSS feed into a list of headline dicts."""
    items = []
    for item in ET.fromstring(xml_bytes).iter("item"):
        title = item.findtext("title", "").strip()
        source = item.findtext("source", "").strip()
        # Google appends " - Source" to the title; remove it since we show the source separately
        if source and title.endswith(" - " + source):
            title = title[: -len(" - " + source)]
        published = parsedate_to_datetime(item.findtext("pubDate"))
        items.append({
            "title": title,
            "source": source,
            "link": item.findtext("link", "").strip(),
            "published": published.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        })
    return items


def fetch_news(ticker, name):
    """Headlines for one stock. If Google says "too many requests" (HTTP 429), wait and try once more."""
    request = urllib.request.Request(build_url(ticker, name), headers=HEADERS)
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return parse_rss(response.read())
    except urllib.error.HTTPError as error:
        if error.code != 429:
            raise
        time.sleep(20)
        with urllib.request.urlopen(request, timeout=20) as response:
            return parse_rss(response.read())


def previous_items(output_file):
    """Headlines saved by the last run, so a failed fetch doesn't wipe a stock's news."""
    try:
        with open(output_file, encoding="utf-8") as f:
            return json.load(f).get("items", [])
    except (FileNotFoundError, json.JSONDecodeError):
        return []


def update(stocks, output_file):
    """Fetch headlines for a list of stocks and write them to output_file."""
    cutoff = datetime.now(timezone.utc) - timedelta(days=MAX_AGE_DAYS)

    all_items = []
    errors = []
    previous = previous_items(output_file)
    for row in stocks:
        ticker, name = row["ticker"], row["name"]
        try:
            items = fetch_news(ticker, name)
        except Exception as error:
            errors.append(f"{ticker}: {error} (beholder forrige nyheter)")
            all_items += [i for i in previous if i["ticker"] == ticker]   # keep last run's headlines
            continue

        recent = [i for i in items if datetime.fromisoformat(i["published"].replace("Z", "+00:00")) >= cutoff]
        recent.sort(key=lambda i: i["published"], reverse=True)

        seen_titles = set()
        for item in recent:
            if item["title"].lower() in seen_titles:
                continue  # same story syndicated by several sites
            seen_titles.add(item["title"].lower())
            all_items.append({"ticker": ticker, "name": name, **item})
            if len(seen_titles) == MAX_ITEMS_PER_STOCK:
                break
        time.sleep(1)  # be polite to Google

    all_items.sort(key=lambda i: i["published"], reverse=True)
    output = {
        "updated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "items": all_items,
        "errors": errors,
    }
    with open(output_file, "w", encoding="utf-8") as f:
        json.dump(output, f, indent=2, ensure_ascii=False)

    print(f"{output_file}: saved {len(all_items)} headlines.")
    for message in errors:
        print("  ERROR", message)


def read_watchlist(path):
    """Stocks on the watchlist (watchlist.json from fetch_watchlist.py), if there is one."""
    try:
        with open(path, encoding="utf-8") as f:
            return [{"ticker": i["ticker"], "name": i["name"]} for i in json.load(f).get("items", [])]
    except (FileNotFoundError, json.JSONDecodeError):
        return []


def main():
    # "--watchlist-only": just the watchlist (used right after a new suggestion; fewer Google searches)
    if "--watchlist-only" not in sys.argv:
        update(read_holdings(HOLDINGS_FILE), OUTPUT_FILE)
    update(read_watchlist(WATCHLIST_FILE), WATCHLIST_OUTPUT_FILE)


if __name__ == "__main__":
    main()
