"""
Fetch price history needed for comparisons and write market_history.json:

  benchmark   "What if every deposit and withdrawal had gone into OSEBX instead?"
              - units: how many index units the deposits would have bought (page uses
                today's live OSEBX level x units to get the value now)
              - curve: weekly points (date, net deposits so far, OSEBX alternative value)
  year_start  The portfolio's value on 31 December last year (holdings from
              transactions.csv x closing prices that day + cash), for "Gain this year".

Uses only the Python standard library and the reading/FIFO code in build_portfolio.py.

Run locally:   python fetch_market_history.py
On GitHub:     run daily by .github/workflows/update-calendar.yml
"""

import json
import time
import urllib.request
from datetime import date, datetime, timedelta, timezone

from build_portfolio import TICKERS_FILE, TRANSACTIONS_FILE, current_holdings, number, read_tickers, read_transactions
from fetch_prices import BENCHMARK_SYMBOL, FX_SYMBOLS

OUTPUT_FILE = "market_history.json"
HISTORY_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?period1={start}&period2={end}&interval=1d"
HEADERS = {"User-Agent": "Mozilla/5.0 (portfolio-tracker)"}


# ---------- Yahoo ----------

def fetch_closes(symbol, start, end):
    """Daily closing prices as a sorted list of (date, close) between two dates."""
    to_unix = lambda d: int(datetime(d.year, d.month, d.day, tzinfo=timezone.utc).timestamp())
    url = HISTORY_URL.format(symbol=symbol, start=to_unix(start), end=to_unix(end + timedelta(days=1)))
    request = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(request, timeout=30) as response:
        result = json.load(response)["chart"]["result"][0]
    return parse_closes(result)


def parse_closes(result):
    timestamps = result.get("timestamp") or []
    closes = result["indicators"]["quote"][0].get("close") or []
    points = [(datetime.fromtimestamp(t, tz=timezone.utc).date(), c) for t, c in zip(timestamps, closes) if c]
    return sorted(points)


def close_on(points, day):
    """Last close on or before `day` (the first one after, if `day` is before the series starts)."""
    before = [c for d, c in points if d <= day]
    return before[-1] if before else points[0][1]


# ---------- Benchmark ----------

def benchmark(cashflows, points):
    """Put each deposit into the index (and take each withdrawal out) on the same day."""
    units = 0.0
    deposits = 0.0
    curve = []
    flows = sorted(cashflows)
    i = 0
    last_week = None
    for day, close in points:
        while i < len(flows) and flows[i][0] <= day:
            units += flows[i][1] / close_on(points, flows[i][0])
            deposits += flows[i][1]
            i += 1
        week = day.isocalendar()[:2]
        if units and week != last_week:            # one point per week keeps the file small
            curve.append([day.isoformat(), round(deposits), round(units * close)])
            last_week = week
    if points and units:
        day, close = points[-1]
        curve.append([day.isoformat(), round(deposits), round(units * close)])
    return {"units": units, "curve": curve}


# ---------- Value at the start of the year ----------

def year_start_value(rows, tickers, year_end):
    """Holdings and cash on year_end (from transactions) valued at that day's closing prices."""
    rows_then = [r for r in rows if r["date"] <= year_end]
    if not rows_then:
        return None
    cash = number(rows_then[-1]["Saldo"])
    holdings = current_holdings(rows_then)
    window = (year_end - timedelta(days=14), year_end)

    fx = {"NOK": 1.0}
    lines, missing = [], []
    for h in holdings:
        ticker = tickers.get(h["isin"], {}).get("ticker")
        try:
            if not ticker:
                raise ValueError("ticker mangler i tickers.csv")
            price = close_on(fetch_closes(ticker, *window), year_end)
            if h["currency"] not in fx:
                fx[h["currency"]] = close_on(fetch_closes(FX_SYMBOLS[h["currency"]], *window), year_end)
            value = h["shares"] * price * fx[h["currency"]]
            lines.append({"name": h["name"], "ticker": ticker, "shares": h["shares"], "price": price,
                          "currency": h["currency"], "value_nok": round(value, 2)})
        except Exception as error:
            missing.append(f"{h['name']}: {error}")
        time.sleep(0.5)

    return {
        "date": year_end.isoformat(),
        "cash": round(cash, 2),
        "value_nok": round(sum(l["value_nok"] for l in lines) + cash, 2),
        "holdings": lines,
        "missing": missing,
    }


# ---------- Main ----------

def main():
    rows = read_transactions(TRANSACTIONS_FILE)
    tickers = read_tickers(TICKERS_FILE)
    today = date.today()
    errors = []

    cashflows = [(r["date"], r["amount"]) for r in rows if r["type"] in ("INNSKUDD", "UTTAK INTERNT")]
    try:
        points = fetch_closes(BENCHMARK_SYMBOL, cashflows[0][0] - timedelta(days=10), today)
        bench = {"symbol": BENCHMARK_SYMBOL, **benchmark(cashflows, points)}
    except Exception as error:
        errors.append(f"{BENCHMARK_SYMBOL}: {error}")
        bench = None

    try:
        year_start = year_start_value(rows, tickers, date(today.year - 1, 12, 31))
    except Exception as error:
        errors.append(f"year start: {error}")
        year_start = None

    # keep yesterday's numbers for whatever failed today
    try:
        with open(OUTPUT_FILE, encoding="utf-8") as f:
            previous = json.load(f)
        bench = bench or previous.get("benchmark")
        year_start = year_start or previous.get("year_start")
    except (FileNotFoundError, json.JSONDecodeError):
        pass

    output = {
        "updated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "benchmark": bench,
        "year_start": year_start,
        "errors": errors,
    }
    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        json.dump(output, f, indent=2, ensure_ascii=False)

    print(f"Benchmark: {'ok' if bench else 'missing'}, {len(bench['curve']) if bench else 0} weekly points")
    if year_start:
        print(f"Value {year_start['date']}: {year_start['value_nok']:,.0f} NOK "
              f"({len(year_start['holdings'])} stocks, {len(year_start['missing'])} missing)")
        for m in year_start["missing"]:
            print("  MISSING", m)
    for e in errors:
        print("  ERROR", e)


if __name__ == "__main__":
    main()
