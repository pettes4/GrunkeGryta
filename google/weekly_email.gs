/**
 * Grunkegryta – weekly summary by email (Google Apps Script)
 *
 * Reads the same data files as the web page and sends a short summary:
 * value and change since about a week ago, the indices and the best/worst stock over the
 * same days, the coming week (reports, ex-dividend dates, birthdays) and new watchlist
 * suggestions. Index levels come from Yahoo; everything else from the page's files.
 *
 * Setup (once), at script.google.com:
 *   1. New project, paste this file in.
 *   2. Project settings (gear) -> Script properties -> add
 *        RECIPIENTS = email addresses, comma separated
 *   3. Run sendWeeklySummary once from the editor: approve access, check the email.
 *   4. Run createWeeklyTrigger once: sends every Friday around 17:00 Oslo time.
 *
 * The addresses live in the script properties, never in the (public) repo.
 */

const SITE = "https://pettes4.github.io/GrunkeGryta/";
const DAY_MS = 24 * 3600 * 1000;

// The meeting every other Monday at 20:00 (same as on the page), counted from the first one
const MEETING = { name: "GrunkeGryta", first: "2026-12-14", everyDays: 14 };

function sendWeeklySummary() {
  const recipients = PropertiesService.getScriptProperties().getProperty("RECIPIENTS");
  if (!recipients) throw new Error("Add the script property RECIPIENTS first (Project settings).");

  const data = loadData();
  const summary = buildSummary(data);
  MailApp.sendEmail({ to: recipients, subject: summary.subject, htmlBody: summary.html });
}

// Run once: a weekly trigger on Fridays between 17 and 18 Oslo time (removes older copies first)
function createWeeklyTrigger() {
  ScriptApp.getProjectTriggers()
    .filter((t) => t.getHandlerFunction() === "sendWeeklySummary")
    .forEach((t) => ScriptApp.deleteTrigger(t));
  ScriptApp.newTrigger("sendWeeklySummary").timeBased()
    .onWeekDay(ScriptApp.WeekDay.FRIDAY).atHour(17).inTimezone("Europe/Oslo").create();
}

// ---------- data ----------

function fetchText(file) {
  const response = UrlFetchApp.fetch(SITE + file + "?t=" + Date.now(), { muteHttpExceptions: true });
  if (response.getResponseCode() !== 200) throw new Error(`Could not read ${file} (${response.getResponseCode()})`);
  return response.getContentText();
}

function readCsv(text) {
  const [header, ...lines] = text.trim().split(/\r?\n/).map((line) => line.split(","));
  return lines.map((cells) => Object.fromEntries(header.map((h, i) => [h, cells[i]])));
}

function loadData() {
  const data = {
    holdings: readCsv(fetchText("data/holdings.csv")),
    valueLog: readCsv(fetchText("data/value_log.csv")),
    birthdays: readCsv(fetchText("input/birthdays.csv")),
    prices: JSON.parse(fetchText("data/prices.json")),
    history: JSON.parse(fetchText("data/history.json")),
    market: JSON.parse(fetchText("data/market_history.json")),
    calendar: JSON.parse(fetchText("data/calendar.json")),
    watchlist: JSON.parse(fetchText("data/watchlist.json")),
  };
  // daily closes per held stock, for the change this week
  data.charts = {};
  for (const row of data.holdings) {
    const file = data.market.charts[row.name];
    if (file) data.charts[row.ticker] = JSON.parse(fetchText(file)).closes;
  }
  return data;
}

// ---------- the summary ----------

function buildSummary(data) {
  const today = osloDate(new Date());
  const weekAgo = osloDate(new Date(Date.now() - 7 * DAY_MS));
  const weekAhead = osloDate(new Date(Date.now() + 7 * DAY_MS));
  const { quotes, fx } = data.prices;

  // Start point: the daily value log a week ago, else the weekly history point before that.
  // Every "since" figure below (portfolio, indices, stocks) uses this same date.
  const logged = lastOnOrBefore(data.valueLog, weekAgo);
  const curvePoint = data.market.portfolio_curve.filter(([d]) => d <= weekAgo).pop();
  const start = logged ? { date: logged.date, value: Number(logged.value_nok) }
    : curvePoint ? { date: curvePoint[0], value: curvePoint[1] } : null;
  const since = start ? start.date : weekAgo;

  // value now: shares x live price x exchange rate, plus cash
  let valueNow = 0;
  const stocks = [];
  for (const row of data.holdings) {
    if (row.ticker === "CASH") { valueNow += Number(row.shares); continue; }
    const quote = quotes[row.ticker];
    if (!quote) continue;
    valueNow += Number(row.shares) * quote.price * (fx[row.currency] || 1);
    const before = closeOnOrBefore(data.charts[row.ticker] || [], since);
    if (before) stocks.push({ name: row.name, change: quote.price / before - 1 });
  }

  // gain since the start date, not counting money paid in or out in between
  const deposits = data.history.cashflows
    .filter((c) => c.date > since && c.date <= today).reduce((sum, c) => sum + c.amount, 0);
  const gain = start ? valueNow - start.value - deposits : null;
  const gainPct = start ? gain / start.value : null;

  // the indices over the same days, in their own currency (as they are usually quoted)
  const indices = (data.prices.benchmarks || []).map((b) => {
    const before = indexCloseOnOrBefore(b.symbol, since);
    return before ? `${b.name} ${percent(b.price / before - 1)}` : null;
  }).filter(Boolean);

  stocks.sort((a, b) => b.change - a.change);
  const best = stocks[0], worst = stocks[stocks.length - 1];

  // the coming week
  const coming = data.calendar.events
    .filter((e) => e.date > today && e.date <= weekAhead)
    .map((e) => ({ date: e.date, text: `${e.name}: ${e.type === "earnings" ? "resultatrapport" : "eks utbytte"}` }));
  for (const b of data.birthdays) {
    const date = nextBirthday(Number(b.day), Number(b.month), today);
    if (date <= weekAhead) coming.push({ date, text: `${b.name} har bursdag 🎂` });
  }
  let meeting = new Date(MEETING.first + "T12:00:00Z");
  while (osloDate(meeting) <= today) meeting = new Date(meeting.getTime() + MEETING.everyDays * DAY_MS);
  if (osloDate(meeting) <= weekAhead) coming.push({ date: osloDate(meeting), text: `${MEETING.name}: møte kl. 20` });
  coming.sort((a, b) => a.date.localeCompare(b.date));

  // new watchlist suggestions this week
  const suggestions = data.watchlist.items.flatMap((item) => item.suggestions
    .filter((s) => s.date > weekAgo)
    .map((s) => `${item.name} (${s.by})`));

  // ---- email ----
  const week = Utilities.formatDate(new Date(), "Europe/Oslo", "w");
  const subject = `Grunkegryta uke ${week}: ${kroner(valueNow)}` + (gainPct !== null ? ` (${percent(gainPct)})` : "");
  const sinceLabel = `Siden ${shortDate(since)}`;
  const line = (label, text) => `<tr><td style="color:#667;padding:3px 14px 3px 0;vertical-align:top;white-space:nowrap">${label}</td><td style="padding:3px 0">${text}</td></tr>`;
  const rows = [
    line("Verdi", `<b>${kroner(valueNow)}</b>`),
    gain !== null ? line(sinceLabel, `<b style="color:${gain >= 0 ? "#1b7f5a" : "#b3412e"}">${signed(gain)} kr (${percent(gainPct)})</b>`) : "",
    indices.length ? line("Indeksene", indices.join(", ")) : "",
    best ? line("Best", `${escapeHtml(best.name)} ${percent(best.change)}`) : "",  // over the same days
    worst && worst !== best ? line("Svakest", `${escapeHtml(worst.name)} ${percent(worst.change)}`) : "",
    coming.length ? line("Neste uke", coming.map((c) => `${shortDate(c.date)} ${escapeHtml(c.text)}`).join("<br>")) : "",
    suggestions.length ? line("Nye forslag", escapeHtml(suggestions.join(", "))) : "",
  ].join("");
  const html = `<div style="font-family:Arial,sans-serif;font-size:14px;color:#1d2433;max-width:520px">
    <table style="border-collapse:collapse">${rows}</table>
    <p style="margin-top:16px"><a href="${SITE}">Åpne Grunkegryta</a></p></div>`;
  return { subject, html };
}

// Index close on or before `day` from Yahoo (null if Yahoo can't be reached)
function indexCloseOnOrBefore(symbol, day) {
  const url = `https://query1.finance.yahoo.com/v8/finance/chart/${encodeURIComponent(symbol)}?range=3mo&interval=1d`;
  try {
    const result = JSON.parse(UrlFetchApp.fetch(url, { muteHttpExceptions: true }).getContentText()).chart.result[0];
    const closes = result.timestamp.map((t, i) => [osloDate(new Date(t * 1000)), result.indicators.quote[0].close[i]])
      .filter(([, close]) => close !== null);
    return closeOnOrBefore(closes, day);
  } catch (error) {
    console.log(`${symbol}: ${error}`);
    return null;
  }
}

// ---------- small helpers ----------

function osloDate(date) { return Utilities.formatDate(date, "Europe/Oslo", "yyyy-MM-dd"); }

function closeOnOrBefore(closes, day) {
  const point = closes.filter(([d]) => d <= day).pop();
  return point ? point[1] : null;
}

function lastOnOrBefore(rows, day) { return rows.filter((r) => r.date <= day).pop() || null; }

function nextBirthday(day, month, today) {
  const year = Number(today.slice(0, 4));
  const pad = (n) => String(n).padStart(2, "0");
  const thisYear = `${year}-${pad(month)}-${pad(day)}`;
  return thisYear > today ? thisYear : `${year + 1}-${pad(month)}-${pad(day)}`;
}

function shortDate(iso) {
  const days = ["søn", "man", "tir", "ons", "tor", "fre", "lør"];
  const [y, m, d] = iso.split("-").map(Number);
  return `${days[new Date(y, m - 1, d).getDay()]} ${d}.${m}.`;
}

function groupThousands(n) { return String(Math.round(Math.abs(n))).replace(/\B(?=(\d{3})+(?!\d))/g, " "); }
function kroner(n) { return (n < 0 ? "−" : "") + groupThousands(n) + " kr"; }
function signed(n) { return (n >= 0 ? "+" : "−") + groupThousands(n); }
function percent(x) { return (x >= 0 ? "+" : "−") + Math.abs(x * 100).toFixed(1).replace(".", ",") + " %"; }

function escapeHtml(text) {
  return String(text).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
}
