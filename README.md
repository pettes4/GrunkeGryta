# Portfolio tracker

A static page showing the value of my stock portfolio, with prices updated
every 15 minutes on weekdays by GitHub Actions.

| File | What it does |
|---|---|
| `index.html` | The page. Reads `holdings.csv` + `prices.json` and calculates everything. |
| `holdings.csv` | My holdings: name, Yahoo ticker, currency, number of shares, total cost in NOK. |
| `fetch_prices.py` | Fetches prices + SEK/DKK→NOK rates from Yahoo, writes `prices.json`. Standard library only. |
| `prices.json` | Latest prices (written by the script, don't edit by hand). |
| `.github/workflows/update-prices.yml` | Runs the script on a schedule and commits `prices.json`. |

## Setup (one time)

1. Create a new **public** repository on GitHub, e.g. `portfolio`.
2. Upload all files, keeping the folder `.github/workflows/` as it is.
   (Easiest: "Add file → Upload files", drag in everything incl. the `.github` folder.)
3. **Settings → Actions → General → Workflow permissions** → choose
   *Read and write permissions* → Save.
4. **Settings → Pages** → Source: *Deploy from a branch*, Branch: `main`, folder `/ (root)` → Save.
5. **Actions** tab → *Update prices* → *Run workflow* to fetch prices right away.
6. After a minute the page is live at `https://<username>.github.io/portfolio/`.

## Changing holdings

Edit `holdings.csv` directly on GitHub. `cost_nok` is total purchase cost in NOK
(from the broker export: `Verdi NOK − Avkast. NOK`). Yahoo tickers end in
`.OL` (Oslo), `.ST` (Stockholm), `.CO` (Copenhagen), `.HE` (Helsinki).

## Testing locally

```
python fetch_prices.py
python -m http.server
```
Then open http://localhost:8000 (opening index.html directly as a file won't work,
because browsers block reading local files from a page).

## Notes

- Prices are delayed (Yahoo ~15 min + schedule interval). GitHub's scheduled runs
  can also start late by several minutes at busy times.
- The schedule is in UTC; during summer time it runs 09:00–18:45 Oslo time instead
  of 08:00–17:45. Both cover market hours.
- Yahoo's endpoint is unofficial. If it stops working, only `fetch_quote()` in
  `fetch_prices.py` needs changing.
