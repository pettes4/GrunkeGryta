# Notes: decisions and considerations

A summary of how Grunkegryta came to look the way it does: what was chosen, what was
considered and dropped, and the pitfalls found along the way. `README.md` describes the files
and the update routine; this file explains the *why*.

## Goals and ground rules

- A shareable page showing the value of the gang's shared Nordic stock portfolio. Delayed
  prices are fine; real-time is not needed.
- Hosted for free: a static GitHub Pages site, with GitHub Actions doing all fetching and
  committing the results as JSON/CSV files.
- Keep it simple and readable: plain HTML/CSS/JavaScript without frameworks, hand-drawn SVG
  charts, and Python scripts that use only the standard library.
- Everyone in the gang pays in the same amount, so there is no per-member split of value or gains.

## Privacy and security

- The repo and page are public. The broker's raw transaction export contains the linked bank
  account number (in *Transaksjonstekst*) and the brokerage account number (in *Portefølje*),
  and the export's file name contains the account number too. **The raw export must never be
  uploaded.** Only the cleaned `transactions.csv` goes in the repo, without the columns Id,
  Portefølje, Transaksjonstekst, Sluttseddelnummer and Verifikationsnummer.
- No tokens, passwords or email addresses in the repo. The weekly email's recipients live in
  the Apps Script's script properties.
- Workflow inputs are passed to scripts as environment variables, never pasted into shell commands.

## Data: the transaction history is the source of truth

- The first version used a holdings list plus a cash figure. It was replaced by the full
  transaction history, so the page can show gains, dividends, cash and history correctly.
- Cost price uses **FIFO lots**, which matches the broker's average cost (GAV). An average-cost
  method gave wrong numbers for stocks bought and sold several times (e.g. SATS, Actic).
- **Realised gain is cash-based**: money in − money out + cost of the shares still held. The
  broker's *Resultat* column was unreliable (it ignores currency effects, missed a fund result
  and lost cost in mergers). With the cash-based method the parts add up exactly to the total.
- **Mergers and spin-offs** are linked so their history follows the new security (`LINKED` in
  `build_portfolio.py`): PGS → TGS, Shelf Drilling North Sea → Shelf Drilling, Odfjell
  Technology → Odfjell Drilling, TKMS → thyssenkrupp, Morrow Bank acceptance shares → Morrow Bank.
- Capital returns (*tilbakebetaling*) reduce the cost of the shares rather than counting as dividends.
- The export comes as UTF-16 with non-breaking spaces in the headers and duplicate column names;
  the build script handles UTF-16/UTF-8/cp1252, `;` or tab, and both date formats.

## Prices and history

- Prices come from Yahoo Finance's unofficial chart endpoint (about 15 minutes delayed). It is
  free and needs no key, but can change or break without notice.
- **Price update schedule.** A 15-minute cron turned out to run only about once an hour, unevenly:
  GitHub delays or skips frequent scheduled runs, worst at :00/:15/:30/:45. Moving to odd minutes
  helped little. Now each weekday has **two starts (05:11 and 10:11 UTC)**, and each run stays
  alive and updates every quarter hour itself until 17:00 UTC.
  - Two starts because one job may run at most **6 hours**, and the trading day is longer. They
    also back each other up when GitHub starts one late (1–2 hours late is common).
  - The long run does *not* hold the shared `commit-data` lock (that would block news and
    calendar for hours); it syncs with the repo before each commit instead.
  - A single manual run does one update; ticking "keep running" makes it loop.
  - Considered: an outside timer (e.g. cron-job.org) starting the workflow. Reliable, but needs
    another account and a token stored outside GitHub.
- GitHub turns off scheduled workflows in public repos after 60 days without repo activity. If
  that happens, it emails first; re-enable in the Actions tab.
- **Value history back to 2021** is computed weekly: shares held × close × exchange rate + cash.
  Yahoo series are checked against our own trade prices (they must agree within about ±25 %);
  if not, the value is interpolated between trade prices. Some old tickers are missing on Yahoo,
  so part of the history is estimated (the page shows how much was valued at market prices).
- Each stock's detail chart shows **5 years** of daily prices, also for stocks we have sold.
  The watchlist keeps 2 years.

## Comparisons

- **OSEBX** (with dividends) was the first benchmark. **S&P 500 and Dow Jones** were added later.
- All three answer the same question: *what if every deposit had gone into this index on the
  same day?* The US indices are converted to NOK at each day's USD rate, since we would have
  bought them with kroner.
- S&P 500 and Dow Jones are price indices without dividends, so they look about 1.5–2 % a year
  worse than OSEBX on equal terms. A dividend-included S&P 500 (`^SP500TR`) is an option if a
  like-for-like comparison is wanted.
- In the value chart, a period shorter than "Alt" restarts the comparison: each index line starts
  at our value on the first day shown, then moves like the index (deposits in the period are added
  as if put into the index). So all lines start at the same point. This needs the index level per
  day, which `market_history.json` stores (daily for the last 400 days, weekly before).
- The annual return is money-weighted (XIRR), because money was paid in at different times.

## Dividends

- The forecast first used our own past payouts, which missed quarterly payers (Vår Energi showed
  one quarter). Now it uses Yahoo's dividends per share by ex-date over the last 12 months ×
  shares held × exchange rate × (1 − our own historical withholding rate).
- A fallback for stocks Yahoo lacks estimates the payout frequency from the gaps between payouts.
  A plain 12-month window double-counted annual payers whose dates shift (e.g. NAS).
- Capital returns without a matching Yahoo ex-date are added from our own payouts.

## News, calendar and key figures

- News: Google News RSS searched per company, in the language of its exchange (Norwegian,
  Swedish, Danish). Google sometimes answers "too many requests" (HTTP 429); the script then
  waits and retries, and keeps the previous headlines rather than showing an empty list.
- Calendar: report and dividend dates from Yahoo's quoteSummary (needs a cookie + "crumb").
  Fully automatic, since the page is only updated when the portfolio changes.
- Key figures (P/E, EV/EBITDA, EBITDA, margins, analysts' target ...) come from the same Yahoo
  request. Figures Yahoo lacks are left out (e.g. no P/E when a company has a loss). EBITDA and
  revenue are in the company's reporting currency (Vår Energi reports in USD).
- The calendar also shows the gang's birthdays and the meeting every other Monday at 20:00
  (from 14 December 2026; `MEETING` in `index.html`). Only the next meeting is listed, so the
  list isn't crowded.

## Watchlist

- Approaches considered: a Google Form + published Google Sheet, GitHub issues, or a page that
  writes to a database. **Chosen: Google Form + Sheet** ("option 1"): anyone in the gang can
  suggest without a GitHub account, and the page's own form posts straight to the Google Form.
- The sheet is read hourly by the news workflow. Names are matched to tickers with Yahoo search
  (exact ticker, then Oslo, Stockholm, Copenhagen, Helsinki, then the first hit). An exact US
  ticker wins, e.g. "ASML" becomes the US listing; write "ASML.AS" for Amsterdam.
- Considered and **dropped**: starting the update the instant someone submits, via Apps Script
  and a GitHub token. Suggestions show up with the hourly run instead.
- Bug fixed: the sheet's timestamps weren't recognised, so every suggestion got today's date on
  every run. Dates are now read in any common format, and a suggestion whose date can't be read
  keeps the date it already had.

## Weekly email

- Two options were considered: a GitHub workflow sending through Gmail (password in repo
  secrets), or **Google Apps Script (chosen)** sending from Petter's Gmail.
- `weekly_email.gs` sends a short summary every Friday around 17:00: value, change since about a
  week ago (net of deposits), the indices and best/worst stock over the same days, next week's
  reports, ex-dividend dates, birthdays and meeting, and new watchlist suggestions.
- Google keeps its own copy of the script: after changes in the repo, paste the file in again.
  The recipients and the Friday trigger stay.
- All recipients see each other's addresses; switching to BCC is a small change if wanted.

## Ideas not done (yet)

- Oslo tickers for some sold stocks (e.g. FRO, BORR, SHLF, ARCH, GCC, PGS, RECSI, SWMA) to value
  more of the early history at market prices instead of estimates.
- 5 years of prices in the watchlist too.
- S&P 500 with dividends (`^SP500TR`) for a fairer comparison.
- Clean-up: duplicate workflow copies in the repo root, a stray `.github/workflows/update-portfolio.ym`
  and `preview-news.png` are left over from early uploads and can be deleted.
