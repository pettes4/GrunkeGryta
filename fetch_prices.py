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

HOLDINGS_FILE = "holdings.csv"
OUTPUT_FILE = "prices.json"

YAHOO_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?range=1d&interval=1d"
HEADERS = {"User-Agent": "Mozilla/5.0 (portfolio-tracker)"}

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

    output = {
        "updated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "quotes": quotes,
        "fx": fx,
        "errors": errors,
    }
    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        json.dump(output, f, indent=2)

    print(f"Fetched {len(quotes)} quotes and {len(fx) - 1} exchange rates.")
    for message in errors:
        print("  ERROR", message)


if __name__ == "__main__":
    main()
