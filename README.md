# Portfolio tracker

Decisions, trade-offs and pitfalls from building the site are summarised in [NOTES.md](NOTES.md).

A static page (GitHub Pages) showing the value of my stock portfolio, its full history
since 2021, and recent news. Prices update every 15 minutes on weekdays, news every hour.

## Files

| File | What it does | Edit by hand? |
|---|---|---|
| `index.html` | The page. | |
| `transactions.csv` | Full transaction history, cleaned (see below). The source of truth. | Replace on each update |
| `tickers.csv` | ISIN → Yahoo ticker and sector, for stocks owned now (and at the last year end). | Add a row when buying a new stock |
| `birthdays.csv` | The gang's birthdays (name, day, month), shown in "Kommende". | Add or remove people |
| `build_portfolio.py` | Turns `transactions.csv` into `holdings.csv` + `history.json`. | |
| `fetch_prices.py` | Fetches prices, exchange rates to NOK and the comparison indices (OSEBX, S&P 500, Dow Jones) into `prices.json`, and logs today's total value in `value_log.csv`. | |
| `fetch_market_history.py` | Daily: price history from Yahoo for every security ever owned (checked against your own trade prices), exchange rates and the comparison indices. Writes `market_history.json` (index comparisons, value week by week since 2021, value on 31 Dec) and one price file per stock in `charts/`. | |
| `fetch_news.py` | Fetches headlines from Google News into `news.json`. Search words in `NEWS_QUERIES`. | Tune searches |
| `fetch_calendar.py` | Fetches upcoming report and dividend dates and key figures (P/E, EV/EBITDA, ...) from Yahoo into `calendar.json`. | |
| `holdings.csv`, `history.json`, `prices.json`, `news.json`, `calendar.json`, `market_history.json`, `value_log.csv`, `charts/` | Generated. | No |
| `.github/workflows/update-portfolio.yml` | Runs `build_portfolio.py` + `fetch_prices.py` when `transactions.csv` or `tickers.csv` changes. | |
| `.github/workflows/update-prices.yml` | Starts twice each weekday (scheduled 05:11 and 10:11 UTC, i.e. 06:11 and 11:11 Oslo in winter; GitHub often starts them 1-2 h late); each run stays alive and runs `fetch_prices.py` every whole quarter hour until 17:00 UTC (GitHub skips frequent scheduled runs, so one long run is more reliable). Manual run: one update, or tick "keep running". | |
| `.github/workflows/update-news.yml` | Runs `fetch_news.py` every hour. | |
| `.github/workflows/update-calendar.yml` | Runs `fetch_calendar.py` and `fetch_market_history.py` once a day. | |

## Updating after trades

1. Export "Transaksjoner og notater" from the broker.
2. Clean it: delete the columns **Id, Portefølje, Transaksjonstekst, Sluttseddelnummer,
   Verifikationsnummer** (Transaksjonstekst contains bank account numbers).
3. Save as `transactions.csv` (semicolon-separated, as Excel saves it) and upload it,
   replacing the old one. Never upload the raw export: the repo is public.
4. If you bought a stock that isn't in `tickers.csv`, add a line `ISIN,TICKER,SECTOR`
   (Yahoo tickers end in `.OL` Oslo, `.ST` Stockholm, `.CO` Copenhagen, `.HE` Helsinki).
   The page shows a warning if one is missing.
5. The **Update portfolio** workflow runs automatically. Reload the page after a minute or two.

## How the numbers are calculated

- **Cost of current holdings:** FIFO lots in NOK incl. fees, capital returns lower the cost.
  Matches the broker's GAV.
- **Realised gain:** per security, cash received minus cash paid (in NOK, so currency
  effects count), minus the cost of shares still held. Adds up exactly to the total.
- **Total gain:** value today (stocks + cash) minus net deposits.
- **Annual return:** money-weighted (XIRR) over deposits, withdrawals and today's value.
- **Gain per stock (detail view):** value today + everything received (sales, dividends,
  capital returns) − everything paid (all buys incl. fees). Works across several rounds of
  buying and selling. Click a stock name to open it; the link (`#aksje=Name`) can be shared.
- **Compared with indices:** every deposit/withdrawal is "invested" in OSEBX, S&P 500 and Dow Jones
  on the same day; the value today is compared with ours. OSEBX includes dividends; S&P 500 and
  Dow Jones are price indices (no dividends), converted to NOK with each day's USDNOK rate.
  The list of indices is `BENCHMARKS` in `fetch_prices.py`.
- **Value over time:** before the daily value log started, the value is calculated week by week:
  shares held that day × closing price × exchange rate + cash. Securities Yahoo has no (matching)
  prices for are valued from the prices you traded at, joined by straight lines; the page shows the share.
- **This year:** value now − value on 31 Dec − net deposits this year.
- **Expected dividends:** what each stock paid per share in the last 12 months × shares owned now.
- **Mergers and spin-offs** are merged into one row via `LINKED` in `build_portfolio.py`.
  If a new one happens, add it there.

## Testing locally

```
python build_portfolio.py
python fetch_prices.py
python -m http.server
```
Then open http://localhost:8000.

## Notes

- Prices are delayed (Yahoo ~15 min + up to 15 min until the next round). The twice-daily starts can be late; the first prices of the day may then come later.
- The schedule is in UTC (08:00–17:45 Oslo time in winter, an hour later in summer).
- Calendar dates come from Yahoo and are missing for some smaller companies. Dates marked
  "anslått" are Yahoo's estimates and can move.
- Yahoo's and Google's feeds are unofficial. If one breaks, only the fetch function
  in that script needs changing.

## Watchlist (watchlist.html)

The gang suggests stocks with the form on `watchlist.html`. The form posts to a Google Form;
the answers land in a Google Sheet, which is published as CSV and read by `fetch_watchlist.py`
every hour (via the Update news workflow). Links are in `config.json`.

| File | What it does |
|---|---|
| `watchlist.html` | The watchlist page: suggestion form, cards with price and change since suggested, upcoming dates, news. |
| `config.json` | Links to the Google Form (where the page sends suggestions) and the published sheet (CSV). |
| `fetch_watchlist.py` | Reads the sheet, finds Yahoo tickers (names or tickers both work), fetches prices. Writes `watchlist.json`. |
| `watchlist_news.json`, `watchlist_calendar.json` | Generated by `fetch_news.py` / `fetch_calendar.py`, like for the portfolio. |
| `style.css` | Shared look for both pages. |

**Remove a stock:** delete its row(s) in the Google Sheet.
**Wrong stock found:** write the ticker instead (e.g. `KOG.OL`) in the sheet.

### Weekly email

`weekly_email.gs` is a Google Apps Script that emails a short summary every Friday around 17:00
(value and change since a week ago, the indices, best/worst stock, the coming week and new watchlist
suggestions). It reads the page's own files, plus index levels from Yahoo. Setup steps are at the top
of the file. The recipients are stored in the script's properties (`RECIPIENTS`), not in this repo.

### Key figures

Each stock's detail view (portfolio and watchlist) shows key figures from Yahoo: market value, P/E,
forward P/E, EV/EBITDA, EBITDA, revenue, profit margin, P/B, dividend yield, debt/equity and the
analysts' average price target. `fetch_calendar.py` fetches them every morning together with the
dates (stored as `figures` in `calendar.json` / `watchlist_calendar.json`); `key_figures.js` shows
them. Figures Yahoo doesn't have (e.g. P/E for a company with a loss) are left out.
