"""
Fetch the latest prices for the stocks in holdings.csv and write them to prices.json.

Uses only the Python standard library. Prices come from Yahoo Finance's
public chart endpoint (unofficial, normally delayed ~15 min for Nordic exchanges).

Run locally:   python fetch_prices.py
On GitHub:     run automatically by .github/workflows/update-prices.yml
"""

import csv
import json
import time
import urllib.request
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

HOLDINGS_FILE = "holdings.csv"
OUTPUT_FILE = "prices.json"

YAHOO_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?range=1d&interval=1d"
HEADERS = {"User-Agent": "Mozilla/5.0 (portfolio-tracker)"}

# The index we compare against: Oslo Børs Benchmark Index (OSEBX), incl. dividends
BENCHMARK_SYMBOL = "OSEBX.OL"

# One line per day with the portfolio's total value (stocks + cash), for the value chart
VALUE_LOG_FILE = "value_log.csv"

# Yahoo symbols for converting a currency to NOK
FX_SYMBOLS = {"SEK": "SEKNOK=X", "DKK": "DKKNOK=X", "EUR": "EURNOK=X", "USD": "USDNOK=X"}


def read_holdings(path):
    """Stock rows from holdings.csv (the cash line, ticker CASH, has no price to fetch)."""
    with open(path, encoding="utf-8") as f:
        return [row for row in csv.DictReader(f) if row["ticker"] != "CASH"]


def fetch_quote(symbol):
    """Return price, previous close, currency and market time for one Yahoo symbol."""
    url = YAHOO_URL.format(symbol=symbol)
    request = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(request, timeout=20) as response:
        data = json.load(response)

    meta = data["chart"]["result"][0]["meta"]
    previous_close = meta.get("previousClose") or meta.get("chartPreviousClose")
    return {
        "price": meta["regularMarketPrice"],
        "previous_close": previous_close,
        "currency": meta.get("currency"),
        "market_time": meta.get("regularMarketTime"),  # unix seconds
    }


def load_previous_output(path):
    """Old prices.json, used as fallback if a single fetch fails."""
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {"quotes": {}, "fx": {}}


def portfolio_value(holdings_path, quotes, fx):
    """Total value in NOK (stocks + cash), or None if any stock is missing a price."""
    with open(holdings_path, encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    total = 0.0
    for row in rows:
        shares = float(row["shares"])
        if row["ticker"] == "CASH":
            total += shares
            continue
        quote, rate = quotes.get(row["ticker"]), fx.get(row["currency"])
        if not quote or not rate:
            return None    # don't log a value that is too low because a price is missing
        total += shares * quote["price"] * rate
    return round(total, 2)


def update_value_log(path, value):
    """Write today's value (Oslo date). Later runs the same day replace the line, so the last one wins.
    With value None (a price was missing), the log is left as it is."""
    today = datetime.now(ZoneInfo("Europe/Oslo")).date().isoformat()
    log = {}
    try:
        with open(path, encoding="utf-8") as f:
            log = {row["date"]: row["value_nok"] for row in csv.DictReader(f)}
    except FileNotFoundError:
        pass
    if value is not None:
        log[today] = value
    with open(path, "w", encoding="utf-8") as f:
        f.write("date,value_nok\n")
        for date in sorted(log):
            f.write(f"{date},{log[date]}\n")


def main():
    holdings = read_holdings(HOLDINGS_FILE)
    previous = load_previous_output(OUTPUT_FILE)

    quotes = {}
    fx = {"NOK": 1.0}
    errors = []

    # Stock prices
    for row in holdings:
        symbol = row["ticker"]
        try:
            quotes[symbol] = fetch_quote(symbol)
        except Exception as error:
            errors.append(f"{symbol}: {error}")
            if symbol in previous["quotes"]:
                quotes[symbol] = previous["quotes"][symbol]  # keep last known price
        time.sleep(0.5)  # be polite to Yahoo

    # Exchange rates for the currencies we actually hold
    currencies = {row["currency"] for row in holdings} - {"NOK"}
    for currency in sorted(currencies):
        try:
            fx[currency] = fetch_quote(FX_SYMBOLS[currency])["price"]
        except Exception as error:
            errors.append(f"{currency}NOK: {error}")
            if currency in previous["fx"]:
                fx[currency] = previous["fx"][currency]

    # Benchmark index
    try:
        benchmark = {"symbol": BENCHMARK_SYMBOL, **fetch_quote(BENCHMARK_SYMBOL)}
    except Exception as error:
        errors.append(f"{BENCHMARK_SYMBOL}: {error}")
        benchmark = previous.get("benchmark")

    output = {
        "updated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "quotes": quotes,
        "fx": fx,
        "benchmark": benchmark,
        "errors": errors,
    }
    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        json.dump(output, f, indent=2)

    value = portfolio_value(HOLDINGS_FILE, quotes, fx)
    update_value_log(VALUE_LOG_FILE, value)   # also creates the file if it doesn't exist yet

    print(f"Fetched {len(quotes)} quotes and {len(fx) - 1} exchange rates. Portfolio value: {value}")
    for message in errors:
        print("  ERROR", message)


if __name__ == "__main__":
    main()
