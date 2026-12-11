// Key figures (P/E, EV/EBITDA, ...) for one stock, shared by index.html and watchlist.html.
// The figures come from Yahoo via fetch_calendar.py ("figures" in calendar.json and
// watchlist_calendar.json). Missing figures are simply left out.

const oneDecimal = new Intl.NumberFormat("nb-NO", { minimumFractionDigits: 1, maximumFractionDigits: 1 });

// 1 234 567 890 -> "1,2 mrd. NOK", 45 600 000 -> "45,6 mill. NOK"
function bigAmount(value, currency) {
  const abs = Math.abs(value);
  const [scaled, unit] = abs >= 1e9 ? [value / 1e9, "mrd."] : abs >= 1e6 ? [value / 1e6, "mill."] : [value, ""];
  return [oneDecimal.format(scaled), unit, currency || ""].filter(Boolean).join(" ");
}

const ratio = (value) => oneDecimal.format(value);
const percentOf = (fraction) => `${oneDecimal.format(fraction * 100)} %`;

// [label, explanation shown on hover, text] for each figure the stock has
function keyFigureRows(f) {
  const rows = [];
  const add = (key, label, explain, text) => { if (f[key] !== undefined && f[key] !== null) rows.push([label, explain, text(f[key])]); };
  add("market_cap", "Markedsverdi", "Hva hele selskapet er verdt på børs", (v) => bigAmount(v, f.currency));
  add("pe", "P/E", "Kurs delt på resultat per aksje, siste 12 måneder", ratio);
  add("forward_pe", "P/E neste 12 mnd", "Kurs delt på analytikernes forventede resultat", ratio);
  add("ev_ebitda", "EV/EBITDA", "Selskapsverdi inkl. gjeld delt på driftsresultat før avskrivninger", ratio);
  add("ebitda", "EBITDA", "Driftsresultat før avskrivninger, siste 12 måneder", (v) => bigAmount(v, f.financial_currency));
  add("revenue", "Omsetning", "Siste 12 måneder", (v) => bigAmount(v, f.financial_currency));
  add("profit_margin", "Overskuddsmargin", "Resultat etter skatt delt på omsetning, siste 12 måneder", percentOf);
  add("price_to_book", "P/B", "Markedsverdi delt på bokført egenkapital", ratio);
  add("dividend_yield", "Utbytteavkastning", "Forventet utbytte neste 12 måneder delt på kursen", percentOf);
  add("debt_to_equity", "Gjeld/egenkapital", "Rentebærende gjeld delt på egenkapital", (v) => `${Math.round(v)} %`);
  add("target_price", f.analysts ? `Kursmål, snitt av ${f.analysts} analytikere` : "Analytikernes kursmål",
      "Snittet av analytikernes kursmål", (v) => `${oneDecimal.format(v)} ${f.currency || ""}`);
  return rows;
}

// Fills the block (a heading + <dl>) for one stock, or hides it if Yahoo has nothing
function renderKeyFigures(blockId, listId, figures) {
  const rows = figures ? keyFigureRows(figures) : [];
  document.getElementById(blockId).hidden = rows.length === 0;
  document.getElementById(listId).innerHTML = rows.map(([label, explain, text]) =>
    `<div title="${explain}"><dt>${label}</dt><dd>${text}</dd></div>`).join("");
}
