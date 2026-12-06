// Grunkegryta watchlist: start the "Update watchlist" workflow on GitHub as soon as someone
// submits the suggestion form, so the stock shows up on watchlist.html within a couple of minutes.
//
// This code lives in the Google Sheet that collects the form answers (Extensions -> Apps Script),
// not on the website. The GitHub key is stored in the script's properties (GITHUB_TOKEN), which
// only the sheet's owner can see. See README.md, section "Instant updates".

const OWNER = "pettes4";
const REPO = "GrunkeGryta";
const WORKFLOW = "update-watchlist.yml";

// Runs on every form answer (set up as an "On form submit" trigger).
function onFormSubmit(event) {
  const answer = (question) => ((event.namedValues[question] || [""])[0] || "").trim();
  startWorkflow({
    stock: answer("Aksje"),
    suggested_by: answer("Foreslått av"),
    reason: answer("Hvorfor"),
  });
}

function startWorkflow(inputs) {
  const token = PropertiesService.getScriptProperties().getProperty("GITHUB_TOKEN");
  const url = `https://api.github.com/repos/${OWNER}/${REPO}/actions/workflows/${WORKFLOW}/dispatches`;
  const response = UrlFetchApp.fetch(url, {
    method: "post",
    contentType: "application/json",
    headers: { Authorization: "Bearer " + token, Accept: "application/vnd.github+json" },
    payload: JSON.stringify({ ref: "main", inputs: inputs }),
    muteHttpExceptions: true,
  });
  // 204 = started. Anything else is shown under "Executions" in Apps Script.
  console.log(response.getResponseCode(), response.getContentText());
}

// Run this once by hand from the editor to check that the key works (starts the workflow without a new stock).
function testStart() {
  startWorkflow({ stock: "", suggested_by: "", reason: "" });
}
