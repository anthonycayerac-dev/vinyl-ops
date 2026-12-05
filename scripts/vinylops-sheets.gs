// VinylOps <-> Google Sheets (Apps Script web app). Paste this file into an Apps Script project.
// Deploy: Deploy > New deployment > Web app; Execute as: Me; Who has access: Anyone.
// SECURITY: the /exec URL is reachable by anyone who knows it, so TOKEN is the only protection.
// Use a long random value, keep the web app URL private, and only list your own sheets in ALLOWED.
// Put the same TOKEN and the deployment URL in config/gsheets.json (never commit that file).
const TOKEN = "CHANGE_ME_LONG_RANDOM_TOKEN";
const ALLOWED = ["YOUR_COLLECTION_SPREADSHEET_ID", "YOUR_ORDERS_SPREADSHEET_ID"];

function _sheet(id, name) {
  if (ALLOWED.indexOf(id) < 0) throw new Error("spreadsheet not allowed");
  const ss = SpreadsheetApp.openById(id);
  return name ? ss.getSheetByName(name) : ss.getSheets()[0];
}
function _out(o) { return ContentService.createTextOutput(JSON.stringify(o)).setMimeType(ContentService.MimeType.JSON); }

function doGet(e) {
  try {
    if (e.parameter.token !== TOKEN) return _out({error: "token"});
    const sh = _sheet(e.parameter.id, e.parameter.sheet || "");
    const v = sh.getDataRange().getValues().map(r => r.map(c => c instanceof Date ? Utilities.formatDate(c, Session.getScriptTimeZone(), "dd/MM/yyyy HH:mm") : c));
    return _out({sheet: sh.getName(), values: v});
  } catch (err) { return _out({error: String(err)}); }
}

// body: {token, id, sheet, runs: [{col, row, values: [...]}]}  (1-based col/row)
function doPost(e) {
  try {
    const b = JSON.parse(e.postData.contents);
    if (b.token !== TOKEN) return _out({error: "token"});
    const sh = _sheet(b.id, b.sheet || "");
    let n = 0;
    (b.runs || []).forEach(r => {
      sh.getRange(r.row, r.col, r.values.length, 1).setValues(r.values.map(x => [x]));
      n += r.values.length;
    });
    return _out({ok: true, cells: n});
  } catch (err) { return _out({error: String(err)}); }
}
