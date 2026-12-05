"""VinylOps <-> Google Sheets via a personal Apps Script web app (no AI, stdlib only)."""
from __future__ import annotations

import csv
import json
import re
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

from vinyl import ROOT, CTX, load_json, save_json
import ops

CFG = ROOT / "config" / "gsheets.json"
BACKUPS = ROOT / "data" / "backups"
API = "https://api.discogs.com"


def cfg() -> dict:
    return json.loads(CFG.read_text(encoding="utf-8-sig"))


def _num(v):
    if v is None or v == "":
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).replace("€", "").replace("\u202f", "").replace(" ", "").replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


# ---------- transport ----------
def read_sheet(which: str, csv_path: str | None = None) -> list[list]:
    if csv_path:
        with open(csv_path, newline="", encoding="utf-8-sig") as f:
            return [r for r in csv.reader(f)]
    c = cfg()
    if not c.get("webapp_url"):
        sys.exit("config/gsheets.json: webapp_url vide (deployer l'Apps Script, voir scripts/vinylops-sheets.gs) ou utiliser --csv")
    q = urllib.parse.urlencode({"token": c["token"], "id": c[which]["id"], "sheet": c[which].get("sheet", "")})
    with urllib.request.urlopen(c["webapp_url"] + "?" + q, context=CTX, timeout=120) as r:
        d = json.loads(r.read().decode("utf-8"))
    if d.get("error"):
        raise RuntimeError(d["error"])
    return d["values"]


def backup(which: str, rows: list[list]) -> Path:
    BACKUPS.mkdir(parents=True, exist_ok=True)
    p = BACKUPS / f"{which}-{datetime.now():%Y%m%d-%H%M%S}.csv"
    with p.open("w", newline="", encoding="utf-8-sig") as f:
        csv.writer(f).writerows(rows)
    return p


def to_runs(updates: dict) -> list[dict]:
    """updates {(row1, col1): value} -> contiguous vertical runs."""
    runs = []
    for col in sorted({c for _, c in updates}):
        rows = sorted(r for r, c in updates if c == col)
        start = prev = None
        vals = []
        for r in rows:
            if prev is not None and r == prev + 1:
                vals.append(updates[(r, col)])
            else:
                if vals:
                    runs.append({"col": col, "row": start, "values": vals})
                start, vals = r, [updates[(r, col)]]
            prev = r
        if vals:
            runs.append({"col": col, "row": start, "values": vals})
    return runs


def write_cells(which: str, rows: list[list], updates: dict, dry: bool) -> str:
    if not updates:
        return "rien a ecrire"
    bk = backup(which, rows)
    runs = to_runs(updates)
    if dry:
        plan = BACKUPS / f"plan-{which}-{datetime.now():%Y%m%d-%H%M%S}.json"
        plan.write_text(json.dumps(runs, ensure_ascii=False, default=str)[:2_000_000], encoding="utf-8")
        return f"DRY-RUN: {len(updates)} cellules, {len(runs)} plages (backup {bk.name}, plan {plan.name})"
    c = cfg()
    total = 0
    for i in range(0, len(runs), 40):
        body = json.dumps({"token": c["token"], "id": c[which]["id"], "sheet": c[which].get("sheet", ""),
                           "runs": runs[i:i + 40]}).encode("utf-8")
        req = urllib.request.Request(c["webapp_url"], data=body, headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, context=CTX, timeout=300) as r:
            d = json.loads(r.read().decode("utf-8"))
        if d.get("error"):
            raise RuntimeError(d["error"])
        total += d.get("cells", 0)
    return f"ecrit {total} cellules (backup {bk.name})"


# ---------- collection-valo ----------
def cmd_collection_valo(api, args) -> None:
    rows = read_sheet("collection", getattr(args, "csv", None))
    head = [str(h).strip() for h in rows[0]]
    ix = {h: i for i, h in enumerate(head)}
    need = ["Release ID", "Valeur Estimee (EUR)", "Prix Min Marche (EUR)", "Prix Median NM (EUR)", "Nb en vente",
            "Tendance", "Delta (EUR)", "Derniere MAJ"]
    miss = [n for n in need if n not in ix]
    if miss:
        sys.exit(f"colonnes manquantes: {miss}")
    cache = load_json("prices.json", {}) or {}
    today = datetime.now().strftime("%Y-%m-%d")
    stamp = datetime.now().strftime("%d/%m/%Y %H:%M")
    updates, movers, total, n_ok = {}, [], 0.0, 0
    limit = getattr(args, "limit", 0) or 0
    done = 0
    for r_i, row in enumerate(rows[1:], start=2):
        row = row + [""] * (len(head) - len(row))
        rid = str(row[ix["Release ID"]]).strip().split(".")[0]
        if not rid.isdigit():
            continue
        if limit and done >= limit:
            v = _num(row[ix["Valeur Estimee (EUR)"]])
            total += v or 0
            continue
        done += 1
        p = cache.get(rid)
        if not p or p.get("date") != today:
            try:
                st = api.get(f"{API}/marketplace/stats/{rid}?curr_abbr=EUR") or {}
                try:
                    sug = api.get(f"{API}/marketplace/price_suggestions/{rid}") or {}
                except Exception:
                    sug = {}
                nm = (sug.get("Near Mint (NM or M-)") or {}).get("value")
                p = {**(cache.get(rid) or {}), "date": today, "kind": (cache.get(rid) or {}).get("kind", "collection"),
                     "lowest": (st.get("lowest_price") or {}).get("value"), "num_for_sale": st.get("num_for_sale"),
                     "sugg_nm": round(nm, 2) if nm else None}
                cache[rid] = p
            except Exception as e:
                print(f"r{rid} erreur {e}", file=sys.stderr)
                continue
            if done % 100 == 0:
                save_json("prices.json", cache)
                print(f"  {done} releases...", file=sys.stderr)
        ref, kind = ops.reference(p)
        old = _num(row[ix["Valeur Estimee (EUR)"]])
        if ref is None:
            total += old or 0
            continue
        n_ok += 1
        ref = round(float(ref), 2)
        total += ref
        delta = round(ref - old, 2) if old is not None else None
        if delta is None or abs(delta) < 1:
            tend = "Stable"
        else:
            tend = f"{delta:+.2f}EUR ({delta / old * 100:+.1f}%)" if old else f"{delta:+.2f}EUR"
        vals = {"Valeur Estimee (EUR)": ref, "Prix Min Marche (EUR)": p.get("lowest") if p.get("lowest") is not None else "",
                "Prix Median NM (EUR)": p.get("sugg_nm") if p.get("sugg_nm") is not None else "",
                "Nb en vente": p.get("num_for_sale") if p.get("num_for_sale") is not None else "",
                "Tendance": tend, "Delta (EUR)": delta if delta is not None else "", "Derniere MAJ": stamp}
        buy = _num(row[ix["Prix d'achat (EUR)"]]) if "Prix d'achat (EUR)" in ix else None
        if buy:
            if "Marge (EUR)" in ix:
                vals["Marge (EUR)"] = round(ref - buy, 2)
            if "Multiple x" in ix:
                vals["Multiple x"] = round(ref / buy, 2)
        for h, v in vals.items():
            updates[(r_i, ix[h] + 1)] = v
        if delta:
            movers.append({"rid": rid, "artist": row[ix.get("Artiste", 1)], "title": row[ix.get("Titre", 2)], "old": old,
                           "new": ref, "delta": delta, "ref_kind": kind})
    save_json("prices.json", cache)
    movers.sort(key=lambda m: m["delta"])
    summary = {"date": stamp, "releases": len(rows) - 1, "updated": n_ok, "total": round(total, 2),
               "top_up": movers[::-1][:8], "top_down": movers[:8],
               "note": "valeur = plus bas en vente, sinon prix suggere Discogs NM (pas une mediane de ventes)",
               "dry_run": bool(getattr(args, "dry_run", False))}
    save_json("collection_valo.json", summary)
    print(f"collection: {n_ok} valorises / {len(rows) - 1}, total {total:.2f} EUR")
    print(write_cells("collection", rows, updates, getattr(args, "dry_run", False) or bool(getattr(args, "csv", None))))


# ---------- orders-sync ----------
def _evidence() -> list[str]:
    ev = []
    for l in (load_json("today.json", {}) or {}).get("logistics") or []:
        if re.search(r"retir|livr|reçu", l.get("title", ""), re.I):
            ev.append(f"{l.get('title')} {l.get('detail')}")
    return ev


def cmd_orders_sync(api, args) -> None:
    rows = read_sheet("orders", getattr(args, "csv", None))
    head = [str(h).strip() for h in rows[0]]
    ix = {h: i for i, h in enumerate(head)}
    for h in ("Date", "Article", "Statut livraison", "Tracking"):
        if h not in ix:
            sys.exit(f"colonne manquante: {h}")
    updates = {}
    # colonnes VinylOps ajoutees a droite (jamais sur les colonnes existantes)
    for name in ("Délai (j)", "Contrôle VinylOps"):
        if name not in ix:
            ix[name] = len(head)
            head.append(name)
            updates[(1, ix[name] + 1)] = name
    ev = _evidence()
    sales = {o["id"]: o for o in (load_json("orders.json", {}) or {}).get("orders", [])}
    today = datetime.now()
    res = {"open": [], "late": [], "delivered": [], "unknown_old": 0}
    for r_i, row in enumerate(rows[1:], start=2):
        row = list(row) + [""] * (len(head) - len(row))
        subj = str(row[ix.get("Sujet email", 0)])
        art = str(row[ix["Article"]])
        status = str(row[ix["Statut livraison"]])
        track = str(row[ix["Tracking"]]).strip()
        price = _num(row[ix.get("Prix (€)", 0)]) if "Prix (€)" in ix else None
        try:
            d = datetime.strptime(str(row[ix["Date"]])[:10], "%d/%m/%Y")
        except ValueError:
            continue
        age = (today - d).days
        not_order = re.search(r"offre|back in stock|nouveau message|wishlist|favori", subj + " " + art, re.I) and not track
        if not_order:
            ctrl = "hors commande"
        elif re.search(r"livr|retir|delivered|reçu par", status, re.I):
            ctrl = "livré"
        elif track and any(track in e for e in ev):
            ctrl = "livré (mail)"
        elif age > 60:
            ctrl = "ancien, statut inconnu"
        elif age > 21:
            ctrl = f"en retard (>21 j)"
        elif age > 10 and not track:
            ctrl = "à vérifier (pas de tracking)"
        else:
            ctrl = "en cours"
        item = {"date": d.strftime("%d/%m/%Y"), "article": art[:90], "plateforme": row[ix.get("Plateforme", 0)],
                "prix": price, "tracking": track, "age": age, "ctrl": ctrl}
        if ctrl.startswith("livré"):
            if age <= 30:
                res["delivered"].append(item)
        elif ctrl.startswith("en retard") or ctrl.startswith("à vérifier"):
            res["late"].append(item)
        elif ctrl == "en cours":
            res["open"].append(item)
        elif ctrl.startswith("ancien"):
            res["unknown_old"] += 1
        new = {"Délai (j)": "" if ctrl in ("hors commande",) or ctrl.startswith("livré") else age, "Contrôle VinylOps": ctrl}
        for h, v in new.items():
            cur = row[ix[h]] if ix[h] < len(row) else ""
            if str(cur) != str(v):
                updates[(r_i, ix[h] + 1)] = v
    res["date"] = today.strftime("%d/%m/%Y %H:%M")
    res["discogs_sales_open"] = [{"id": k, "status": o["status"], "buyer": o["buyer"]} for k, o in sales.items()
                                 if o["status"] not in ("Shipped",) and not o["status"].startswith("Cancelled")]
    res["note"] = "Achats Discogs et Vinted: pas d'API; statuts deduits du sheet + mails deja parses."
    res["dry_run"] = bool(getattr(args, "dry_run", False) or getattr(args, "csv", None))
    save_json("orders_sync.json", res)
    print(f"commandes: {len(res['open'])} en cours, {len(res['late'])} en retard/a verifier, "
          f"{len(res['delivered'])} livrees (30 j), {res['unknown_old']} anciennes inconnues")
    print(write_cells("orders", rows, updates, res["dry_run"]))
