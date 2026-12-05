# VinylOps

A small, dependency-free **Python CLI that runs a Discogs record collection like an operations desk**: valuation, watchlists for rare and limited pressings, duplicate detection, order tracking, Google Sheets sync, and a local release watch that pushes alerts to your phone.

It is the tool behind a real collector's day-to-day workflow, and it is operated alongside a **Grok Bot** agent: the agent reads the CLI output, the generated desk and the config notes, verifies stock and prices live before any recommendation, and flags what needs a human decision. The CLI works fine on its own without any agent.

> Some user-facing strings (CLI help, desk page, alerts, sheet column names) are in French, the author's language. The code and configuration are documented here in English.

## Features

- **Collection sync** from the Discogs API (collection, wantlist, marketplace inventory, collection value) with a built-in rate limiter (stays under Discogs' 60 requests/minute, retries on HTTP 429).
- **Holdings report** (`report`): size, top artists by count, decades, adds per month, limited/coloured/signed heuristic, **exact duplicate release detection**, masters with 3+ variants. Offline, no API calls.
- **"Do I already own this?"** (`owned`) by artist, title, release id or master id, so you never buy a duplicate.
- **Market watch** (`market`, `prices`): lowest price and number for sale on every wantlist and inventory item, price reference (lowest listing + Discogs suggested NM price), flags when your own listing is far above or exactly at the floor.
- **Spend ledger** (`spend`): compares what you paid (`data/spend.csv`) to the reference price and labels each purchase *good deal* / *market price* / *FOMO*.
- **Seller order tracking** (`orders`): Discogs seller orders and buyer messages, with flags for orders to ship, unpaid invoices and new buyer messages.
- **Google Sheets sync** (`collection-valo`, `orders-sync`) through a small Apps Script web app: writes valuation columns into your collection sheet, and cross-checks a purchase-tracking sheet (delivery status, delays, missing tracking). Every write is backed up locally first, and `--dry-run` / `--csv` let you test without touching the sheet.
- **Local release watch** (`watch`): polls Reddit (`r/VinylReleases`, ...) and a list of Shopify record shops, filters for exclusives, signed, numbered, picture discs, test pressings (regex lists in `config/watch.json`), highlights your watched artists, and de-duplicates alerts.
- **Alerts**: desktop toast (Windows), a local notifications page, and **push notifications to your phone via [ntfy](https://ntfy.sh)** for urgent / to-do items.
- **Living HTML desk** (`desk`): a single local page with logistics, hits, wantlist lows, inventory flags and spend.
- **Scheduling**: PowerShell scripts that register Windows Scheduled Tasks, and a bash wrapper plus an example `launchd` agent and `.webloc` shortcut generator for macOS.

## Requirements

Python 3.9+. Standard library only, so there is nothing to `pip install` (`requirements.txt` is intentionally empty).

## Setup

```bash
git clone https://github.com/anthonycayerac-dev/vinyl-ops.git
cd vinyl-ops

cp .env.example .env            # then edit it
# DISCOGS_TOKEN=...             personal access token: https://www.discogs.com/settings/developers
# DISCOGS_USERNAME=your_discogs_username

python vinyl.py sync            # first full sync (creates data/)
python vinyl.py report
```

The token is read from the `DISCOGS_TOKEN` environment variable first, then from `.env`. It is never printed or written anywhere. `.env`, `data/` and real config files are git-ignored.

## Usage

```text
python vinyl.py <command>
```

| Command | What it does | Needs Discogs API |
|---|---|---|
| `sync [--skip-collection]` | Pull collection, wantlist, inventory, value into `data/raw/` | yes |
| `report` | Holdings report from the last sync, written to `data/reports/` | no |
| `owned <artist / title / release id>` | Is it already in the collection? | no |
| `check <release_id>` | Live check of one release: stats, cheapest listings | yes |
| `market` | Lowest price / number for sale for wantlist and inventory | yes |
| `prices` | Price reference (lowest + suggested NM) for wantlist, inventory, recent adds | yes |
| `spend` | Ledger `data/spend.csv` vs reference: good deal / market / FOMO | yes |
| `orders` | Seller orders and buyer messages, with to-do flags | yes |
| `briefing` | `sync` + `market` + `report` + `orders` + `prices` + alerts (the daily job) | yes |
| `watch [--prime]` | Release watch (Reddit + Shopify shops); `--prime` marks everything as seen without alerting | no |
| `notify-test` | Send a test push through ntfy | no |
| `collection-valo [--csv F] [--dry-run] [--limit N]` | Value the collection sheet and write the value columns | yes + Sheets |
| `orders-sync [--csv F] [--dry-run]` | Reconcile the purchase-tracking sheet | yes + Sheets |
| `desk` | Regenerate `data/desk.html` | no |

Run `python vinyl.py watch --prime` once before scheduling `watch`, otherwise the first run treats every current item as new.

`scripts/spend_import.py` merges a JSON list of purchases (for example extracted from order e-mails) into `data/spend.csv` without duplicates and attaches the matching Discogs release when unambiguous. See `examples/spend.example.csv` for the ledger columns.

## Configuration

Real config files live in `config/` and are git-ignored. Copy each example and edit it:

| File | Used by | Purpose |
|---|---|---|
| `config/watch.json` (from `watch.example.json`) | `watch` | Sources (Reddit subs, Shopify shops), include/exclude regexes, priority keywords |
| `config/artists.json` (from `artists.example.json`) | `watch` | Artists to highlight (`priority: closed` silences an artist) |
| `config/notify.json` (from `notify.example.json`) | alerts | ntfy server, topic, levels that trigger a push |
| `config/gsheets.json` (from `gsheets.example.json`) | Sheets commands | Apps Script web app URL, shared token, spreadsheet ids |
| `config/profile.example.yaml`, `watchlist.example.yaml`, `radars.example.yaml` | humans / AI agents | Taste, active dossiers and radars; context notes that are not read by the Python code |

Optional environment variables: `DISCOGS_USER_AGENT`, `VINYLOPS_KEEP_IDS` (comma-separated release ids you decided to keep; an alert fires if one is listed for sale), `VINYLOPS_ROOT` (project root for the shell wrapper).

### ntfy push alerts

Pick a **long random topic name**: on the public ntfy.sh server, anyone who knows the topic can read your alerts. Put it in `config/notify.json`, subscribe to it in the ntfy phone app, then run `python vinyl.py notify-test`.

### Google Sheets sync

1. Create an Apps Script project and paste `scripts/vinylops-sheets.gs`.
2. Replace `TOKEN` with a long random value and list your spreadsheet ids in `ALLOWED`.
3. Deploy as a web app (execute as you; access "Anyone"). The deployment URL (the `/exec` link) and the token are the only protection, so **keep both private**.
4. Put the URL, token and spreadsheet ids in `config/gsheets.json`.

The collection sheet needs these (French) headers: `Release ID`, `Valeur Estimee (EUR)`, `Prix Min Marche (EUR)`, `Prix Median NM (EUR)`, `Nb en vente`, `Tendance`, `Delta (EUR)`, `Derniere MAJ`. The orders sheet needs `Date` (dd/mm/yyyy), `Article`, `Statut livraison`, `Tracking`; VinylOps appends its own columns on the right and never overwrites yours. See `gsheets.py` for the details.

## Scheduling

**Windows** (Task Scheduler):

```powershell
powershell -ExecutionPolicy Bypass -File scripts\register-tasks.ps1          # briefing + watch
powershell -ExecutionPolicy Bypass -File scripts\register-sheets-tasks.ps1   # sheet jobs
powershell -ExecutionPolicy Bypass -File scripts\create-shortcuts.ps1        # desktop shortcuts
```

**macOS / Linux**:

```bash
bash scripts/run-vinylops.sh briefing        # retries once after 2 min, logs to data/logs/
bash scripts/create-shortcuts.sh           # .webloc shortcuts on the Desktop (macOS)
# scheduling: copy scripts/com.example.vinylops.plist to ~/Library/LaunchAgents/, edit the path, then
launchctl load ~/Library/LaunchAgents/com.example.vinylops.plist
```

Notes: the desktop toast uses PowerShell and only works on Windows; on macOS rely on the ntfy push and the local notifications page.

## Repository layout

```text
vinyl.py              CLI entry point, Discogs client, sync / report / owned / check / market
ops.py                orders, price reference, spend ledger, release watch, notifications, ntfy
gsheets.py            Google Sheets sync (collection-valo, orders-sync)
desk.py               generates the local HTML desk
scripts/              wrappers, scheduler registration, Apps Script, spend importer
config/*.example.*    configuration templates
examples/             example ledger
data/                 generated at runtime (git-ignored)
```

## Privacy

Everything runs locally. Your Discogs token, config, collection data and sheet ids stay on your machine and are git-ignored. The only outbound calls are to the Discogs API, the watched shops and Reddit, your own Apps Script web app, and the ntfy server you configure.

## License

MIT, see [LICENSE](LICENSE).
