"""
Build holdings.csv and history.json from the full transaction history (transactions.csv).

Uses only the Python standard library.

  transactions.csv  cleaned broker export (no account numbers), newest first
  tickers.csv       ISIN -> Yahoo ticker, for stocks you currently own

Writes:
  holdings.csv      current holdings incl. cash line (read by the page and fetch_prices.py)
  history.json      all-time figures: deposits, dividends, realised gains, fees, closed positions

How gains are counted (all in NOK, so currency effects are included):
  - Cost of shares you still own: FIFO lots, like the broker (capital returns lower the cost).
  - Realised gain per security: cash received from it minus cash paid for it,
    minus the cost of any shares still held. This always adds up to the true total.

Run locally:   python build_portfolio.py
On GitHub:     run automatically by .github/workflows/update-portfolio.yml
"""

import csv
import json
from collections import defaultdict
from datetime import datetime, timezone

TRANSACTIONS_FILE = "input/transactions.csv"
TICKERS_FILE = "input/tickers.csv"
HOLDINGS_FILE = "data/holdings.csv"
HISTORY_FILE = "data/history.json"

# Transaction types (as the broker names them) that change how many shares you hold.
# Dividend rows also have a "Totalt antall" column, but it is 0 there and must be ignored.
POSITION_TYPES = {
    "KJØPT", "SALG",
    "BYTTE INNLEGG VP", "BYTE INLÄGG VP", "BYTTE UTTAK VP", "BYTTE UTTAK VERDIPAPIR",
    "UTBYTTE INNLEGG VP", "TILDELING INNLEGG RE", "UTSKILLING FISJON IN",
    "SLETTING DESIM. UTTA", "SLETTING UTTAK VP", "INNLØSN. UTTAK VP",
}

# Cash received for shares without a normal sale (share exchange, fractional shares, fund fee rebate)
CASH_SETTLEMENT_TYPES = {"INNL. VP LIKVID", "SLETTING DESIM. LIKV", "TILBAKEBET. FOND AVG"}

# Mergers and spin-offs: the first security's history belongs to the second one.
# Their results are shown as one row, e.g. "TGS (inkl. PGS)".
LINKED = {
    "PGS": "TGS",
    "Shelf Drilling North Sea": "Shelf Drilling",
    "Odfjell Technology": "Odfjell Drilling",
    "TKMS AG + Co KGaA": "thyssenkrupp AG",
    "MORROW BANK ASA ACCEPT": "Morrow Bank",
}


# ---------- Reading the files ----------

def number(text):
    """'1 234,56' -> 1234.56, '' -> 0.0"""
    text = (text or "").strip().replace("\xa0", "").replace(" ", "").replace(",", ".")
    return float(text) if text else 0.0


def parse_date(text):
    """Accepts both 05.12.2026 (Excel) and 2026-12-05 (raw broker export)."""
    text = text.strip()
    fmt = "%d.%m.%Y" if "." in text else "%Y-%m-%d"
    return datetime.strptime(text, fmt).date()


def read_text(path):
    raw = open(path, "rb").read()
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("cp1252")


def read_transactions(path):
    """Rows as dicts, oldest first. Repeated headers (Valuta) become Valuta, Valuta_1, Valuta_2, ..."""
    lines = read_text(path).splitlines()
    delimiter = ";" if lines[0].count(";") > lines[0].count("\t") else "\t"
    reader = csv.reader(lines, delimiter=delimiter)

    header, seen = [], defaultdict(int)
    for name in next(reader):
        name = name.strip()
        header.append(name if seen[name] == 0 else f"{name}_{seen[name]}")
        seen[name] += 1

    rows = []
    for values in reader:
        if not any(v.strip() for v in values):
            continue
        row = dict(zip(header, values))
        row["date"] = parse_date(row["Bokføringsdag"])
        row["type"] = row["Transaksjonstype"].strip()
        row["name"] = row["Verdipapir"].strip()
        row["amount"] = number(row["Beløp"])
        rows.append(row)

    rows.reverse()                       # file is newest first; we want oldest first
    rows.sort(key=lambda r: r["date"])   # stable sort keeps same-day order
    return rows


def read_tickers(path):
    """ISIN -> {"ticker": ..., "sector": ...} (sector may be empty)."""
    with open(path, encoding="utf-8") as f:
        return {row["isin"].strip(): {"ticker": row["ticker"].strip(), "sector": (row.get("sector") or "").strip()}
                for row in csv.DictReader(f)}


# ---------- Current holdings (FIFO) ----------

def current_holdings(rows):
    """Shares and cost in NOK for each security you own now.
    Each buy is a lot with its NOK cost incl. fees; sales use up the oldest lots first;
    capital returns (TILBAKEBETALING) lower the cost of the lots still held."""
    lots = defaultdict(list)          # ISIN -> list of [shares, cost_nok], oldest first
    info = {}

    for r in rows:
        key = r["ISIN"].strip() or r["name"]
        if r["type"] in POSITION_TYPES:
            held = sum(lot[0] for lot in lots[key])
            change = number(r["Totalt antall"]) - held
            if change > 0:
                cost = -r["amount"] if r["type"] == "KJØPT" else 0.0   # shares received in swaps: no cost here
                lots[key].append([change, cost])
            elif change < 0:
                remove_oldest(lots[key], -change)

            info.setdefault(key, {"name": r["name"], "isin": r["ISIN"].strip(), "currency": "NOK"})
            if r["type"] == "KJØPT":
                # the stock's own currency is the currency of "Kjøpsverdi" (SEK, DKK, ...)
                info[key]["currency"] = r["Valuta_2"].strip() or "NOK"

        elif r["type"] == "TILBAKEBETALING" and lots[key]:
            held = sum(lot[0] for lot in lots[key])
            for lot in lots[key]:
                lot[1] -= r["amount"] * lot[0] / held

    holdings = []
    for key, key_lots in lots.items():
        shares = sum(lot[0] for lot in key_lots)
        if shares > 1e-9:
            cost = sum(lot[1] for lot in key_lots)
            holdings.append({**info[key], "shares": round(shares, 6), "cost_nok": round(cost, 2)})
    return holdings


def remove_oldest(key_lots, shares_to_remove):
    """FIFO: take shares from the oldest lots first, keeping cost per share of what remains."""
    while shares_to_remove > 1e-9 and key_lots:
        lot_shares, lot_cost = key_lots[0]
        if lot_shares <= shares_to_remove + 1e-9:
            key_lots.pop(0)
            shares_to_remove -= lot_shares
        else:
            remaining = lot_shares - shares_to_remove
            key_lots[0] = [remaining, lot_cost * remaining / lot_shares]
            shares_to_remove = 0


# ---------- History ----------

TRADE_LABELS = {"KJØPT": "buy", "SALG": "sell"}
PAYOUT_LABELS = {"UTBYTTE": "dividend", "KUPONGSKATT": "withholding", "TILBAKEBETALING": "capital_return"}


def record_for_detail(stock, r):
    """Keep the rows a stock's detail view shows: trades, swaps/spin-offs and payouts."""
    shares = number(r["Antall"])
    if r["type"] in POSITION_TYPES:
        if r["type"] == "KJØPT":
            stock["currency"] = r["Valuta_2"].strip() or "NOK"
        stock["trades"].append({
            "date": r["date"].isoformat(),
            "type": TRADE_LABELS.get(r["type"], "event"),
            "name": r["name"],
            "shares": shares,
            "price": number(r["Kurs"]),
            "currency": r["Valuta_2"].strip() or r["Valuta_1"].strip() or "NOK",
            "amount": round(r["amount"], 2),
            "shares_after": number(r["Totalt antall"]),
        })
    elif r["type"] in PAYOUT_LABELS or r["type"] in CASH_SETTLEMENT_TYPES:
        stock["payouts"].append({
            "date": r["date"].isoformat(),
            "type": PAYOUT_LABELS.get(r["type"], "settlement"),
            "shares": shares,
            "amount": round(r["amount"], 2),
        })


def stock_details(per_stock, holdings):
    """Everything the page needs to show one stock's full history (held or sold)."""
    held = defaultdict(lambda: {"shares": 0.0, "cost": 0.0, "isin": ""})
    for h in holdings:
        key = LINKED.get(h["name"], h["name"])
        held[key]["shares"] += h["shares"]
        held[key]["cost"] += h["cost_nok"]
        held[key]["isin"] = h["isin"]

    details = {}
    for name, s in per_stock.items():
        if not s["trades"]:
            continue        # never owned (e.g. a fund fee rebate only)
        others = sorted(s["parts"] - {name})
        details[name] = {
            "name": f"{name} (inkl. {', '.join(others)})" if others else name,
            "isin": held[name]["isin"] if name in held else "",
            "currency": s["currency"],
            "shares_now": held[name]["shares"] if name in held else 0,
            "cost_now": round(held[name]["cost"], 2) if name in held else 0,
            "paid": round(s["bought"], 2),
            "sold": round(s["sold"], 2),
            "dividends": round(s["dividends"], 2),
            "other_cash": round(s["other_cash"], 2),
            "capital_returns": round(s["capital_returns"], 2),
            "trades": s["trades"],
            "payouts": s["payouts"],
        }
    return details


def history(rows, holdings):
    deposits = withdrawals = brokerage = platform_fees = 0.0
    cashflows = []
    dividends = defaultdict(float)
    withholding = defaultdict(float)
    capital_returns = defaultdict(float)

    # per security (merged per LINKED): cash paid and received, dividends, dates
    per_stock = defaultdict(lambda: {"bought": 0.0, "sold": 0.0, "other_cash": 0.0, "dividends": 0.0,
                                     "capital_returns": 0.0, "first_buy": None, "last_sale": None,
                                     "parts": set(), "currency": "NOK", "trades": [], "payouts": []})

    for r in rows:
        year = r["date"].year
        name = LINKED.get(r["name"], r["name"])
        stock = per_stock[name] if r["name"] else None
        if stock is not None and r["type"] in ("KJØPT", "SALG"):
            stock["parts"].add(r["name"])   # names shown in "(inkl. ...)"; skips temporary swap entries
        if stock is not None:
            record_for_detail(stock, r)

        if r["type"] == "INNSKUDD":
            deposits += r["amount"]
            cashflows.append({"date": r["date"].isoformat(), "amount": r["amount"]})
        elif r["type"] == "UTTAK INTERNT":
            withdrawals += r["amount"]
            cashflows.append({"date": r["date"].isoformat(), "amount": r["amount"]})
        elif r["type"] == "UTBYTTE":
            dividends[year] += r["amount"]
            stock["dividends"] += r["amount"]
        elif r["type"] == "KUPONGSKATT":
            withholding[year] += r["amount"]
            stock["dividends"] += r["amount"]
        elif r["type"] == "TILBAKEBETALING":
            # lowers the cost price, so it is already inside the realised/unrealised gain
            capital_returns[year] += r["amount"]
            stock["other_cash"] += r["amount"]
            stock["capital_returns"] += r["amount"]
        elif r["type"] in CASH_SETTLEMENT_TYPES:
            stock["other_cash"] += r["amount"]
        elif r["type"] in ("PLATTFORMAVGIFT", "PLATTFORMAVG KORR"):
            platform_fees += r["amount"]
        elif r["type"] == "KJØPT":
            stock["bought"] += -r["amount"]
            stock["first_buy"] = stock["first_buy"] or r["date"].isoformat()
        elif r["type"] == "SALG":
            stock["sold"] += r["amount"]
            stock["last_sale"] = r["date"].isoformat()

        brokerage += number(r.get("Totale Avgifter", ""))   # brokerage + currency exchange fees

    # realised = cash in - cash out + cost of shares still held (that part isn't realised yet)
    cost_held = defaultdict(float)
    for h in holdings:
        cost_held[LINKED.get(h["name"], h["name"])] += h["cost_nok"]
    realised_total = sum(s["sold"] - s["bought"] + s["other_cash"] + cost_held[name]
                         for name, s in per_stock.items())

    closed = []
    for name, s in per_stock.items():
        if cost_held[name] or s["last_sale"] is None:
            continue          # still owned, or never sold
        realised = s["sold"] - s["bought"] + s["other_cash"]
        result = realised + s["dividends"]
        others = sorted(s["parts"] - {name})
        closed.append({
            "key": name,
            "name": f"{name} (inkl. {', '.join(others)})" if others else name,
            "first_buy": s["first_buy"],
            "last_sale": s["last_sale"],
            "bought_nok": round(s["bought"], 2),
            "sold_nok": round(s["sold"], 2),
            "realised_nok": round(realised, 2),
            "dividends_nok": round(s["dividends"], 2),
            "result_nok": round(result, 2),
            "result_pct": round(result / s["bought"] * 100, 2) if s["bought"] > 0 else None,
        })
    closed.sort(key=lambda c: c["result_nok"], reverse=True)

    years = sorted(set(dividends) | set(withholding) | set(capital_returns))
    return {
        "first_date": rows[0]["date"].isoformat(),
        "last_date": rows[-1]["date"].isoformat(),
        "deposits": round(deposits, 2),
        "withdrawals": round(withdrawals, 2),
        "cashflows": cashflows,
        "dividends_total": round(sum(dividends.values()), 2),
        "withholding_total": round(sum(withholding.values()), 2),
        "capital_returns_total": round(sum(capital_returns.values()), 2),
        "payouts_by_year": [
            {"year": y, "dividends": round(dividends[y], 2), "withholding": round(withholding[y], 2),
             "capital_returns": round(capital_returns[y], 2)}
            for y in years
        ],
        "realised_total": round(realised_total, 2),
        "brokerage_total": round(brokerage, 2),
        "platform_fees_total": round(platform_fees, 2),
        "closed_positions": closed,
        "stocks": stock_details(per_stock, holdings),
    }


# ---------- Writing ----------

def write_holdings(path, holdings, cash, tickers):
    warnings = []
    with open(path, "w", encoding="utf-8") as f:
        f.write("name,ticker,currency,shares,cost_nok,sector\n")
        for h in sorted(holdings, key=lambda h: h["name"]):
            ticker = tickers.get(h["isin"], {}).get("ticker")
            sector = tickers.get(h["isin"], {}).get("sector") or "Annet"
            if not ticker:
                warnings.append(f"Mangler Yahoo-ticker for {h['name']} ({h['isin']}). Legg den til i tickers.csv.")
                continue
            shares = int(h["shares"]) if float(h["shares"]).is_integer() else h["shares"]
            f.write(f"{h['name'].replace(',', ' ')},{ticker},{h['currency']},{shares},{h['cost_nok']},{sector}\n")
        f.write(f"Kontanter,CASH,NOK,{cash},{cash},Kontanter\n")
    return warnings


def main():
    rows = read_transactions(TRANSACTIONS_FILE)
    tickers = read_tickers(TICKERS_FILE)

    holdings = current_holdings(rows)
    cash = round(number(rows[-1]["Saldo"]), 2)   # cash balance after the newest transaction
    warnings = write_holdings(HOLDINGS_FILE, holdings, cash, tickers)

    output = {
        "generated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "cash": cash,
        **history(rows, holdings),
        "warnings": warnings,
    }
    with open(HISTORY_FILE, "w", encoding="utf-8") as f:
        json.dump(output, f, indent=2, ensure_ascii=False)

    print(f"{len(rows)} transactions, {len(holdings)} holdings, cash {cash:,.2f} NOK")
    for w in warnings:
        print("  WARNING", w)


if __name__ == "__main__":
    main()
