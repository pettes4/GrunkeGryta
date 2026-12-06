"""
Fetch upcoming company dates (quarterly reports, ex-dividend, dividend payment)
for the stocks in holdings.csv (-> calendar.json) and on the watchlist (-> watchlist_calendar.json).

Uses only the Python standard library. Dates come from Yahoo Finance's
"calendarEvents" data (unofficial). Yahoo requires a cookie + "crumb" token
for this endpoint, which the script fetches first.

Coverage varies: some smaller Nordic companies have no dates on Yahoo.

Run locally:   python fetch_calendar.py
On GitHub:     run automatically by .github/workflows/update-calendar.yml
"""

import csv
import http.cookiejar
import json
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

HOLDINGS_FILE = "holdings.csv"
OUTPUT_FILE = "calendar.json"
WATCHLIST_FILE = "watchlist.json"
WATCHLIST_OUTPUT_FILE = "watchlist_calendar.json"

HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36"}
COOKIE_URL = "https://fc.yahoo.com"
CRUMB_URL = "https://query2.finance.yahoo.com/v1/test/getcrumb"
CALENDAR_URL = "https://query2.finance.yahoo.com/v10/finance/quoteSummary/{symbol}?modules=calendarEvents&crumb={crumb}"


def read_holdings(path):
    """Stock rows from holdings.csv (the cash line, ticker CASH, has no dates)."""
    with open(path, encoding="utf-8") as f:
        return [row for row in csv.DictReader(f) if row["ticker"] != "CASH"]


def yahoo_session():
    """An opener that keeps Yahoo's cookie, plus the crumb token Yahoo wants on each request."""
    cookies = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cookies))
    opener.addheaders = list(HEADERS.items())

    try:
        opener.open(COOKIE_URL, timeout=20)   # answers 404, but sets the cookie we need
    except urllib.error.HTTPError:
        pass

    with opener.open(CRUMB_URL, timeout=20) as response:
        crumb = response.read().decode().strip()
    return opener, crumb


def to_date(value):
    """Yahoo gives dates as {"raw": unix seconds, "fmt": "2026-02-12"}."""
    if not value or "raw" not in value:
        return None
    return datetime.fromtimestamp(value["raw"], tz=timezone.utc).date().isoformat()


def parse_calendar(data, ticker, name):
    """Turn one quoteSummary answer into a list of events."""
    result = (data.get("quoteSummary", {}).get("result") or [{}])[0]
    calendar = result.get("calendarEvents", {})
    events = []

    earnings = calendar.get("earnings", {})
    estimated = bool(earnings.get("isEarningsDateEstimate"))
    # Yahoo sometimes gives a date range (two dates) when the exact day isn't known yet
    earnings_dates = [to_date(d) for d in earnings.get("earningsDate", [])]
    if earnings_dates and earnings_dates[0]:
        events.append({"type": "earnings", "date": earnings_dates[0],
                       "estimated": estimated or len(earnings_dates) > 1})

    for key, event_type in (("exDividendDate", "ex_dividend"), ("dividendDate", "dividend_payment")):
        date = to_date(calendar.get(key))
        if date:
            events.append({"type": event_type, "date": date, "estimated": False})

    return [{"ticker": ticker, "name": name, **e} for e in events]


def fetch_events(opener, crumb, ticker, name):
    url = CALENDAR_URL.format(symbol=ticker, crumb=crumb)
    with opener.open(url, timeout=20) as response:
        return parse_calendar(json.load(response), ticker, name)


def read_watchlist(path):
    """Stocks on the watchlist (watchlist.json from fetch_watchlist.py), if there is one."""
    try:
        with open(path, encoding="utf-8") as f:
            return [{"ticker": i["ticker"], "name": i["name"]} for i in json.load(f).get("items", [])]
    except (FileNotFoundError, json.JSONDecodeError):
        return []


def update(stocks, output_file, opener, crumb, login_error):
    """Fetch dates for a list of stocks and write them to output_file."""
    events, errors = [], [login_error] if login_error else []
    if opener:
        for row in stocks:
            try:
                events += fetch_events(opener, crumb, row["ticker"], row["name"])
            except Exception as error:
                errors.append(f"{row['ticker']}: {error}")
            time.sleep(0.5)  # be polite to Yahoo

    # if everything failed, keep yesterday's dates rather than showing nothing
    if not events and stocks:
        try:
            with open(output_file, encoding="utf-8") as f:
                events = json.load(f).get("events", [])
        except (FileNotFoundError, json.JSONDecodeError):
            pass

    events.sort(key=lambda e: (e["date"], e["name"]))
    output = {
        "updated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "events": events,
        "errors": errors,
    }
    with open(output_file, "w", encoding="utf-8") as f:
        json.dump(output, f, indent=2, ensure_ascii=False)

    print(f"{output_file}: saved {len(events)} dates for {len(stocks)} stocks.")
    for message in errors:
        print("  ERROR", message)


def main():
    try:
        opener, crumb = yahoo_session()
        login_error = None
    except Exception as error:
        opener, crumb, login_error = None, "", f"Yahoo login: {error}"

    # "--watchlist-only": just the watchlist (used right after a new suggestion)
    if "--watchlist-only" not in sys.argv:
        update(read_holdings(HOLDINGS_FILE), OUTPUT_FILE, opener, crumb, login_error)
    update(read_watchlist(WATCHLIST_FILE), WATCHLIST_OUTPUT_FILE, opener, crumb, login_error)


if __name__ == "__main__":
    main()
