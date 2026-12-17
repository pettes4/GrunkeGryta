"""
Build watchlist.json from the gang's suggestions.

Suggestions come from a Google Form (on watchlist.html). The form's answers land in a
Google Sheet, which is published as CSV; its link is "sheet_csv_url" in config.json.
Expected columns (the form's questions): Aksje, Foreslått av, Hvorfor. The first column is
the time the answer was sent (added by Google).

For each suggested stock:
  - find its Yahoo ticker (people can write a name like "Kongsberg Gruppen" or a ticker like
    "KOG.OL"); Nordic listings are preferred. Found tickers are remembered between runs.
  - fetch today's price, the price the day it was suggested, two years of daily prices and
    the dividends paid in that period.
Several suggestions of the same stock are merged into one line.

To remove a stock: delete its row(s) in the Google Sheet.

Uses only the Python standard library.
Run locally:   python fetch_watchlist.py
On GitHub:     run every hour by .github/workflows/update-news.yml
"""

import csv
import io
import json
import re
import time
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone

CONFIG_FILE = "input/config.json"
OUTPUT_FILE = "data/watchlist.json"
HEADERS = {"User-Agent": "Mozilla/5.0 (portfolio-tracker)"}
SEARCH_URL = "https://query2.finance.yahoo.com/v1/finance/search?q={query}&quotesCount=8&newsCount=0"
CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?range={range}&interval={interval}&events=div"

# Preferred exchanges, best first: Oslo, Stockholm, Copenhagen, Helsinki
NORDIC_SUFFIXES = [".OL", ".ST", ".CO", ".HE"]


# ---------- Reading the sheet ----------

def read_text(url_or_path):
    """The published sheet (a URL), or a local file for testing."""
    if url_or_path.startswith("http"):
        request = urllib.request.Request(url_or_path, headers=HEADERS)
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.read().decode("utf-8-sig")
    with open(url_or_path, encoding="utf-8-sig") as f:
        return f.read()


def find_column(header, *words):
    """Index of the first column whose title contains one of the words (case-insensitive)."""
    for i, title in enumerate(header):
        if any(w in title.lower() for w in words):
            return i
    return None


def parse_date(text):
    """The date part of Google's answer time, which is written in the sheet's locale:
    6.12.2026 13:10:22, 06.12.2026, 13.10.22, 2026-12-06 13:10:22, 12/6/2026 1:10:22 PM, ...
    Returns None if no date is found."""
    found = re.search(r"(\d{4})-(\d{1,2})-(\d{1,2})", text)
    if found:
        year, month, day = found.groups()
    elif found := re.search(r"(\d{1,2})\.(\d{1,2})\.(\d{4})", text):
        day, month, year = found.groups()
    elif found := re.search(r"(\d{1,2})/(\d{1,2})/(\d{4})", text):
        first, second, year = found.groups()
        # Google's US format is month/day; a first number above 12 can only be a day
        month, day = (second, first) if int(first) > 12 else (first, second)
    else:
        return None
    try:
        return date(int(year), int(month), int(day))
    except ValueError:
        return None


def read_suggestions(text):
    rows = list(csv.reader(io.StringIO(text)))
    if not rows:
        return []
    header = rows[0]
    stock_col = find_column(header, "aksje", "stock")
    by_col = find_column(header, "foreslått", "foreslatt", "navn", "name")
    why_col = find_column(header, "hvorfor", "begrunnelse", "kommentar", "why")
    if stock_col is None:
        raise ValueError(f"Fant ingen kolonne som heter 'Aksje' i arket. Kolonner: {header}")

    suggestions = []
    for row in rows[1:]:
        cell = lambda i: row[i].strip() if i is not None and i < len(row) else ""
        if not cell(stock_col):
            continue
        when = parse_date(cell(0))
        if when is None:
            print(f"Could not read the date in '{cell(0)}'; keeping the earlier date if there is one.")
        suggestions.append({
            "query": cell(stock_col),
            "by": cell(by_col),
            "reason": cell(why_col),
            "date": when.isoformat() if when else None,
        })
    return suggestions


# ---------- Yahoo ----------

def get_json(url):
    request = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.load(response)


def find_ticker(query):
    """Best Yahoo match for a name or ticker: (ticker, name), preferring Nordic listings."""
    quotes = get_json(SEARCH_URL.format(query=urllib.parse.quote(query))).get("quotes", [])
    quotes = [q for q in quotes if q.get("symbol") and q.get("quoteType") in ("EQUITY", "ETF", "MUTUALFUND", None)]
    if not quotes:
        return None, None
    exact = [q for q in quotes if q["symbol"].upper() == query.strip().upper()]   # someone wrote the ticker
    nordic = [q for suffix in NORDIC_SUFFIXES for q in quotes if q["symbol"].endswith(suffix)]
    best = (exact or nordic or quotes)[0]
    return best["symbol"], best.get("longname") or best.get("shortname") or best["symbol"]


def fetch_chart(symbol, range_="1y", interval="1d"):
    data = get_json(CHART_URL.format(symbol=urllib.parse.quote(symbol), range=range_, interval=interval))
    return data["chart"]["result"][0]


def closes_of(result):
    timestamps = result.get("timestamp") or []
    closes = result["indicators"]["quote"][0].get("close") or []
    return sorted((datetime.fromtimestamp(t, tz=timezone.utc).date(), c) for t, c in zip(timestamps, closes) if c)


def dividends_of(result):
    """Dividends per share [(ex-date, amount)] in the period."""
    paid = (result.get("events") or {}).get("dividends") or {}
    return sorted((datetime.fromtimestamp(d["date"], tz=timezone.utc).date(), d["amount"])
                  for d in paid.values() if d.get("amount"))


def close_on(points, day):
    """Last close on or before `day`, or the first close if `day` is before the series."""
    before = [c for d, c in points if d <= day]
    return before[-1] if before else (points[0][1] if points else None)


# ---------- Main ----------

def main():
    with open(CONFIG_FILE, encoding="utf-8") as f:
        config = json.load(f)["watchlist"]
    try:
        with open(OUTPUT_FILE, encoding="utf-8") as f:
            previous = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        previous = {}
    known = previous.get("found_tickers", {})      # lower-case query -> [ticker, name]

    errors, unresolved = [], []
    if not config.get("sheet_csv_url"):
        print("No sheet_csv_url in config.json yet; nothing to do.")
        suggestions = []
    else:
        suggestions = read_suggestions(read_text(config["sheet_csv_url"]))

    # A suggestion whose date couldn't be read keeps the date it got the first time it was seen
    # (only a brand-new one gets today's date), so dates never move forward on their own.
    earlier_dates = {(s["by"], s["reason"]): s["date"]
                     for item in previous.get("items", []) for s in item["suggestions"]}
    for s in suggestions:
        if s["date"] is None:
            s["date"] = earlier_dates.get((s["by"], s["reason"]), date.today().isoformat())

    # one line per stock, with every suggestion of it
    stocks = {}
    for s in suggestions:
        key = s["query"].lower()
        if key not in known:
            try:
                known[key] = list(find_ticker(s["query"]))
            except Exception as error:
                errors.append(f"søk '{s['query']}': {error}")
                continue
            time.sleep(0.4)
        ticker, name = known[key]
        if not ticker:
            unresolved.append(s["query"])
            continue
        stock = stocks.setdefault(ticker, {"ticker": ticker, "name": name, "suggestions": []})
        stock["suggestions"].append({"by": s["by"], "reason": s["reason"], "date": s["date"]})

    items = []
    for ticker, stock in stocks.items():
        try:
            today = fetch_chart(ticker, "5d", "1d")
            history_result = fetch_chart(ticker, "2y", "1d")
        except Exception as error:
            errors.append(f"{ticker}: {error}")
            continue
        meta = today["meta"]
        recent = closes_of(today)
        history = closes_of(history_result)
        added = min(s["date"] for s in stock["suggestions"])
        price = meta.get("regularMarketPrice") or (recent[-1][1] if recent else None)
        previous_close = recent[-2][1] if len(recent) >= 2 else meta.get("chartPreviousClose")
        items.append({
            **stock,
            "name": meta.get("longName") or meta.get("shortName") or stock["name"],
            "currency": meta.get("currency", ""),
            "exchange": meta.get("exchangeName", ""),
            "price": price,
            "previous_close": previous_close,
            "added": added,
            "added_price": close_on(history, date.fromisoformat(added)),
            # daily prices for two years (the card's small chart uses the last year)
            "daily": [[d.isoformat(), round(c, 4)] for d, c in history],
            "dividends": [[d.isoformat(), round(a, 6)] for d, a in dividends_of(history_result)],
        })
        time.sleep(0.4)

    items.sort(key=lambda i: i["added"], reverse=True)
    output = {
        "updated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "items": items,
        "unresolved": sorted(set(unresolved)),
        "found_tickers": known,
        "errors": errors,
    }
    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        json.dump(output, f, indent=1, ensure_ascii=False)

    print(f"{len(suggestions)} suggestions -> {len(items)} stocks on the watchlist")
    for q in output["unresolved"]:
        print("  NOT FOUND", q)
    for e in errors:
        print("  ERROR", e)


if __name__ == "__main__":
    main()
