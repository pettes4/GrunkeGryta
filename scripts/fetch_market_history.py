"""
Fetch price history and write market_history.json + one chart file per stock in charts/.

  benchmarks       "What if every deposit and withdrawal had gone into OSEBX / S&P 500 / Dow Jones
                   instead?" Per index: units (x live level x exchange rate = value now) and a
                   weekly curve in NOK. US indices are converted to NOK at each day's USDNOK rate.
  portfolio_curve  The portfolio's value every week since the first deposit:
                   shares held that day x closing price x exchange rate + cash.
  year_start       The value on 31 December last year, for "Gain this year".
  charts           Stock name -> chart file with daily prices for the last 5 years, for the detail view.

Where prices come from, per security:
  1. Yahoo Finance, using the ticker in tickers.csv, or else found by searching Yahoo for the ISIN.
     Yahoo's prices are checked against the prices you actually traded at; if they don't
     match (wrong listing, wrong currency, ...), they are not used.
  2. Otherwise the prices you traded at, joined by straight lines between trade dates.
     Good enough for small or delisted holdings; the page says how much is estimated.

Uses only the Python standard library and the reading/FIFO code in build_portfolio.py.

Run locally:   python fetch_market_history.py
On GitHub:     run daily by .github/workflows/update-calendar.yml
"""

import json
import os
import re
import time
import urllib.parse
import urllib.request
from bisect import bisect_right
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from statistics import median

from build_portfolio import (LINKED, POSITION_TYPES, TICKERS_FILE, TRANSACTIONS_FILE, number,
                             read_tickers, read_transactions)
from fetch_prices import BENCHMARKS, FX_SYMBOLS

OUTPUT_FILE = "data/market_history.json"
CHARTS_DIR = "data/charts"
CHART_YEARS = 5          # how far back the price chart of each stock goes
DAILY_BENCHMARK_DAYS = 400   # index comparison: daily points this far back, weekly before
HEADERS = {"User-Agent": "Mozilla/5.0 (portfolio-tracker)"}
HISTORY_URL = ("https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
               "?period1={start}&period2={end}&interval=1d&events=div%2Csplit")
SEARCH_URL = "https://query2.finance.yahoo.com/v1/finance/search?q={query}&quotesCount=6&newsCount=0"

# Yahoo suffix for each country prefix of an ISIN, used to pick the right listing
EXCHANGE_SUFFIX = {"NO": ".OL", "SE": ".ST", "DK": ".CO", "FI": ".HE", "DE": ".DE", "FR": ".PA"}
# Yahoo prices must be within this factor of your own trade prices to be trusted
MAX_PRICE_MISMATCH = 1.25


# ---------- Yahoo ----------

def get_json(url):
    request = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.load(response)


def fetch_closes(symbol, start, end, with_dividends=False):
    """Daily closing prices [(date, close)], as they were traded that day (splits undone).
    With with_dividends=True, also the dividends per share [(ex-date, amount)] in that period."""
    to_unix = lambda d: int(datetime(d.year, d.month, d.day, tzinfo=timezone.utc).timestamp())
    data = get_json(HISTORY_URL.format(symbol=urllib.parse.quote(symbol), start=to_unix(start),
                                       end=to_unix(end + timedelta(days=1))))
    result = data["chart"]["result"][0]
    if with_dividends:
        return parse_closes(result), parse_dividends(result)
    return parse_closes(result)


def parse_dividends(result):
    dividends = (result.get("events") or {}).get("dividends") or {}
    return sorted((datetime.fromtimestamp(d["date"], tz=timezone.utc).date(), d["amount"])
                  for d in dividends.values() if d.get("amount"))


def parse_closes(result):
    timestamps = result.get("timestamp") or []
    closes = result["indicators"]["quote"][0].get("close") or []
    points = sorted((datetime.fromtimestamp(t, tz=timezone.utc).date(), c) for t, c in zip(timestamps, closes) if c)

    # Yahoo adjusts old prices for later splits; undo that so prices match the share counts you had then
    splits = (result.get("events") or {}).get("splits") or {}
    for split in splits.values():
        split_day = datetime.fromtimestamp(split["date"], tz=timezone.utc).date()
        ratio = split["numerator"] / split["denominator"]
        points = [(d, c * ratio if d < split_day else c) for d, c in points]
    return points


def search_ticker(isin):
    """Find a Yahoo ticker for an ISIN, preferring the home exchange."""
    quotes = get_json(SEARCH_URL.format(query=isin)).get("quotes", [])
    symbols = [q["symbol"] for q in quotes if q.get("symbol")]
    suffix = EXCHANGE_SUFFIX.get(isin[:2], "")
    home = [s for s in symbols if suffix and s.endswith(suffix)]
    return (home or symbols or [None])[0]


def close_on(points, day):
    """Last close on or before `day`; None if the series starts later."""
    i = bisect_right(points, (day, float("inf")))
    return points[i - 1][1] if i else None


# ---------- What the transactions tell us ----------

def securities(rows):
    """Per security (ISIN, or name if none): name, currency, trade prices and share counts over time."""
    found = {}
    for r in rows:
        if r["type"] not in POSITION_TYPES:
            continue
        key = r["ISIN"].strip() or r["name"]
        s = found.setdefault(key, {"isin": r["ISIN"].strip(), "name": r["name"], "currency": "",
                                   "trade_prices": [], "shares": []})
        if r["type"] == "KJØPT" or (not s["currency"] and r["Valuta_2"].strip()):
            s["currency"] = r["Valuta_2"].strip() or s["currency"]
        if r["type"] in ("KJØPT", "SALG") and number(r["Kurs"]) > 0:
            s["trade_prices"].append((r["date"], number(r["Kurs"])))
        s["shares"].append((r["date"], number(r["Totalt antall"])))
    for s in found.values():
        s["currency"] = s["currency"] or "NOK"
    return found


def shares_on(changes, day):
    i = bisect_right(changes, (day, float("inf")))
    return changes[i - 1][1] if i else 0.0


def cash_on(rows, day):
    """Cash balance after the last transaction on or before `day`."""
    balance = 0.0
    for r in rows:
        if r["date"] > day:
            break
        balance = number(r["Saldo"])
    return balance


def trade_price_line(trade_prices, day):
    """Price estimated from your own trades: straight line between trade dates."""
    if not trade_prices:
        return None
    points = sorted(trade_prices)
    if day <= points[0][0]:
        return points[0][1]
    if day >= points[-1][0]:
        return points[-1][1]
    i = bisect_right(points, (day, float("inf")))
    (d0, p0), (d1, p1) = points[i - 1], points[i]
    span = (d1 - d0).days or 1
    return p0 + (p1 - p0) * (day - d0).days / span


def matches_trades(points, trade_prices):
    """Do Yahoo's prices agree with the prices you actually traded at?"""
    ratios = [price / close_on(points, d) for d, price in trade_prices if close_on(points, d)]
    if not ratios:
        return False
    return 1 / MAX_PRICE_MISMATCH <= median(ratios) <= MAX_PRICE_MISMATCH


# ---------- Building the outputs ----------

def benchmark(cashflows, points):
    """Put each deposit into the index (and take each withdrawal out) on the same day.
    Curve points: [date, net deposits, value of the index alternative, index level (in NOK)].
    The level lets the page restart the comparison at any date (e.g. "last 3 months")."""
    units = deposits = 0.0
    curve, flows, i, last_week = [], sorted(cashflows), 0, None
    daily_from = date.today() - timedelta(days=DAILY_BENCHMARK_DAYS)
    for day, close in points:
        while i < len(flows) and flows[i][0] <= day:
            units += flows[i][1] / (close_on(points, flows[i][0]) or close)
            deposits += flows[i][1]
            i += 1
        week = day.isocalendar()[:2]
        # one point per week keeps the file small; every day recently, for the short periods
        if units and (week != last_week or day >= daily_from):
            curve.append([day.isoformat(), round(deposits), round(units * close), round(close, 4)])
            last_week = week
    if points and units and curve[-1][0] != points[-1][0].isoformat():
        day, close = points[-1]
        curve.append([day.isoformat(), round(deposits), round(units * close), round(close, 4)])
    return {"units": units, "curve": curve}


def value_on(day, secs, prices, fx, rows):
    """Portfolio value on `day`, and how much of it was valued with real (Yahoo) prices."""
    total = from_market = 0.0
    for key, s in secs.items():
        shares = shares_on(s["shares"], day)
        if shares <= 0:
            continue
        price = close_on(prices[key], day) if prices.get(key) else None
        real = price is not None
        if price is None:
            price = trade_price_line(s["trade_prices"], day) or 0.0
        rate = 1.0 if s["currency"] == "NOK" else (close_on(fx.get(s["currency"], []), day) or 0.0)
        value = shares * price * rate
        total += value
        from_market += value if real else 0.0
    cash = cash_on(rows, day)
    return total + cash, from_market + cash


def slug(name):
    """'Novo Nordisk B' -> 'novo-nordisk-b', for file names."""
    name = name.lower().replace("æ", "ae").replace("ø", "o").replace("å", "a").replace("ä", "a").replace("ö", "o")
    return re.sub(r"[^a-z0-9]+", "-", name).strip("-")


def main():
    rows = read_transactions(TRANSACTIONS_FILE)
    tickers = read_tickers(TICKERS_FILE)
    today = date.today()
    errors, notes = [], []

    try:
        with open(OUTPUT_FILE, encoding="utf-8") as f:
            previous = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        previous = {}
    found_tickers = previous.get("found_tickers", {})   # ISIN -> ticker found by search earlier

    secs = securities(rows)
    first_day = rows[0]["date"]

    # 1. a Yahoo ticker for every security
    for key, s in secs.items():
        known = tickers.get(s["isin"], {}).get("ticker")
        if known:
            s["ticker"] = known
        elif s["isin"] in found_tickers:
            s["ticker"] = found_tickers[s["isin"]]
        elif s["isin"]:
            try:
                s["ticker"] = found_tickers[s["isin"]] = search_ticker(s["isin"])
            except Exception as error:
                errors.append(f"search {s['isin']}: {error}")
                s["ticker"] = None
            time.sleep(0.4)
        else:
            s["ticker"] = None

    # 2. daily prices per security, checked against your trade prices
    prices, dividends = {}, {}
    for key, s in secs.items():
        held_now = s["shares"][-1][1] > 0
        # The chart in the detail view shows the last 5 years (longer if the first buy was earlier),
        # up to today, also for stocks we have sold
        start = min(s["shares"][0][0] - timedelta(days=40), today - timedelta(days=CHART_YEARS * 365))
        end = today
        if not s["ticker"]:
            notes.append(f"{s['name']}: ingen ticker, bruker handelskurser")
            continue
        try:
            points, paid = fetch_closes(s["ticker"], start, end, with_dividends=True)
            if matches_trades(points, s["trade_prices"]):
                prices[key] = points
                if held_now:
                    dividends[LINKED.get(s["name"], s["name"])] = {
                        "currency": s["currency"],
                        "per_share": [[d.isoformat(), round(a, 6)] for d, a in paid],
                    }
            else:
                notes.append(f"{s['name']} ({s['ticker']}): Yahoo-kurs stemmer ikke med handelskurser, bruker handelskurser")
        except Exception as error:
            notes.append(f"{s['name']} ({s['ticker']}): {error}")
        time.sleep(0.4)

    # 3. exchange rates and the benchmark indices
    fx = {}
    currencies = {s["currency"] for s in secs.values()} | {b["currency"] for b in BENCHMARKS}
    for currency in sorted(currencies - {"NOK"}):
        try:
            fx[currency] = fetch_closes(FX_SYMBOLS[currency], first_day - timedelta(days=10), today)
        except Exception as error:
            errors.append(f"{currency}NOK: {error}")
    cashflows = [(r["date"], r["amount"]) for r in rows if r["type"] in ("INNSKUDD", "UTTAK INTERNT")]
    old_benchmarks = {b["symbol"]: b for b in previous.get("benchmarks", [])}
    benchmarks = []
    for b in BENCHMARKS:
        try:
            points = fetch_closes(b["symbol"], first_day - timedelta(days=10), today)
            if b["currency"] != "NOK":
                rates = fx[b["currency"]]        # KeyError (-> error below) if the rate is missing
                points = [(d, c * close_on(rates, d)) for d, c in points if close_on(rates, d)]
            benchmarks.append({**b, **benchmark(cashflows, points)})
        except Exception as error:
            errors.append(f"{b['symbol']}: {error}")
            if b["symbol"] in old_benchmarks:
                benchmarks.append(old_benchmarks[b["symbol"]])
        time.sleep(0.4)

    # 4. the portfolio's value every Friday since the first deposit (and today)
    curve, real_total, all_total = [], 0.0, 0.0
    day = first_day + timedelta(days=(4 - first_day.weekday()) % 7)
    while day <= today:
        value, real = value_on(day, secs, prices, fx, rows)
        curve.append([day.isoformat(), round(value)])
        real_total, all_total = real_total + real, all_total + value
        day += timedelta(days=7)
    coverage = round(real_total / all_total * 100, 1) if all_total else 0

    # 5. value on 31 December last year
    year_end = date(today.year - 1, 12, 31)
    year_start = None
    if year_end >= first_day:
        value, real = value_on(year_end, secs, prices, fx, rows)
        estimated = [s["name"] for k, s in secs.items()
                     if shares_on(s["shares"], year_end) > 0 and not (prices.get(k) and close_on(prices[k], year_end))]
        year_start = {"date": year_end.isoformat(), "value_nok": round(value, 2),
                      "cash": round(cash_on(rows, year_end), 2), "missing": estimated}

    # 6. one chart file per stock (detail view), named after the stock as the page knows it
    os.makedirs(CHARTS_DIR, exist_ok=True)
    charts = {}
    for key, points in prices.items():
        s = secs[key]
        page_name = LINKED.get(s["name"], s["name"])
        if LINKED.get(s["name"]) and any(x["name"] == page_name for x in secs.values()):
            continue    # merged stocks show the chart of the security they became
        path = f"{CHARTS_DIR}/{slug(page_name)}.json"
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"name": page_name, "ticker": s["ticker"], "currency": s["currency"],
                       "closes": [[d.isoformat(), round(c, 4)] for d, c in points]}, f, separators=(",", ":"))
        charts[page_name] = path

    output = {
        "updated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "benchmarks": benchmarks,
        "portfolio_curve": curve,
        "market_price_share": coverage,     # % of the curve valued with real market prices
        "year_start": year_start or previous.get("year_start"),
        "charts": charts,
        "dividends": dividends,             # per share, by ex-date, for stocks held now
        "found_tickers": found_tickers,
        "notes": notes,
        "errors": errors,
    }
    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        json.dump(output, f, indent=1, ensure_ascii=False)

    print(f"Prices from Yahoo for {len(prices)} of {len(secs)} securities; "
          f"{coverage} % of the value curve uses market prices")
    print(f"Benchmarks: {', '.join(b['name'] for b in benchmarks) or 'missing'} | "
          f"weekly points: {len(curve)} | charts: {len(charts)}")
    if year_start:
        print(f"Value {year_start['date']}: {year_start['value_nok']:,.0f} NOK, estimated: {year_start['missing']}")
    for n in notes:
        print("  NOTE", n)
    for e in errors:
        print("  ERROR", e)


if __name__ == "__main__":
    main()
