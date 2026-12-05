"""VinylOps v2 - orders, prix de reference, spend ledger, veille sorties, notifications.
Stdlib only. Never prints the token."""
from __future__ import annotations

import csv
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path

from vinyl import ROOT, RAW, CTX, clean_artist, load_json, save_json

DATA = ROOT / "data"
SPEND = DATA / "spend.csv"
SPEND_COLS = ["date", "source", "artist", "title", "release_id", "price_eur", "shipping_eur", "order_ref",
              "status", "release_date", "url", "note"]
# Discogs release ids you decided to KEEP: an alert fires if one is listed For Sale / Draft.
# Comma-separated in the VINYLOPS_KEEP_IDS environment variable, e.g. "1234567,7654321".
KEEP_IDS = {int(x) for x in os.environ.get("VINYLOPS_KEEP_IDS", "").split(",") if x.strip().isdigit()}
API = "https://api.discogs.com"


# ---------------- notifications ----------------
def toast(title: str, body: str, open_path=None) -> str:
    """Windows toast: BurntToast if present, else NotifyIcon balloon. Never raises."""
    t = title.replace("'", "''")[:60]
    b = body.replace("'", "''")[:240]
    ps = (
        "if (Get-Module -ListAvailable BurntToast) { Import-Module BurntToast; "
        f"New-BurntToastNotification -Text '{t}','{b}'; 'burnt' }} else {{ "
        "Add-Type -AssemblyName System.Windows.Forms; Add-Type -AssemblyName System.Drawing; "
        "$n = New-Object System.Windows.Forms.NotifyIcon; $n.Icon = [System.Drawing.SystemIcons]::Information; "
        + (f"$n.add_BalloonTipClicked({{ Start-Process '{open_path}' }}); " if open_path else "")
        + f"$n.Visible = $true; $n.ShowBalloonTip(10000, '{t}', '{b}', 'Info'); "
        "$end=(Get-Date).AddSeconds(15); while((Get-Date) -lt $end){ [System.Windows.Forms.Application]::DoEvents(); Start-Sleep -Milliseconds 200 }; "
        "$n.Dispose(); 'balloon' }"
    )
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps],
                           capture_output=True, text=True, timeout=40)
        return (r.stdout or r.stderr).strip()
    except Exception as e:  # noqa
        return f"toast failed: {e}"


# ---------------- orders ----------------
ACTION_STATUSES = {"New Order", "Payment Received", "Invoice Sent", "Buyer Contacted", "In Progress", "Payment Pending"}


def cmd_orders(api, args=None, quiet=False) -> dict:
    orders = api.paginate(f"{API}/marketplace/orders?per_page=50&sort=last_activity&sort_order=desc", "orders")
    prev = {o["id"]: o for o in (load_json("orders.json", {}) or {}).get("orders", [])}
    out = []
    for o in orders[:40]:
        oid = o.get("id")
        msgs = []
        if o.get("status") not in ("Shipped", "Merged", "Cancelled", "Refund Sent") or oid not in prev \
                or prev[oid].get("last_activity") != o.get("last_activity"):
            m = api.get(f"{API}/marketplace/orders/{oid}/messages?per_page=10") or {}
            msgs = m.get("messages") or []
        else:
            msgs = prev[oid].get("messages") or []
        buyer = (o.get("buyer") or {}).get("username")
        last_buyer = next((x for x in msgs if (x.get("from") or {}).get("username") == buyer), None)
        flags = []
        st = o.get("status") or ""
        if st == "Payment Received":
            flags.append("payee, a expedier")
        elif st in ACTION_STATUSES:
            flags.append(f"statut: {st}")
        if (o.get("next_status") or []) and st.startswith("Cancelled") is False and st == "New Order":
            flags.append("facture a envoyer")
        recent = last_buyer and str(last_buyer.get("timestamp", "")) >= (datetime.now(timezone.utc) - timedelta(days=7)).strftime("%Y-%m-%d")
        if last_buyer and ((oid in prev and prev[oid].get("last_buyer_msg") != last_buyer.get("timestamp"))
                           or (oid not in prev and recent)):
            flags.append("nouveau message acheteur")
        out.append({
            "id": oid, "status": st, "buyer": buyer, "created": o.get("created"),
            "last_activity": o.get("last_activity"),
            "total": (o.get("total") or {}).get("value"), "currency": (o.get("total") or {}).get("currency"),
            "shipping": (o.get("shipping") or {}).get("value"),
            "items": [f"{(i.get('release') or {}).get('description')}" for i in o.get("items") or []],
            "messages": [{"from": (x.get("from") or {}).get("username"), "timestamp": x.get("timestamp"),
                          "subject": x.get("subject"), "message": (x.get("message") or "")[:300]} for x in msgs],
            "last_buyer_msg": last_buyer.get("timestamp") if last_buyer else None,
            "new": oid not in prev, "flags": flags,
        })
    data = {"fetched": datetime.now().isoformat(timespec="minutes"), "orders": out,
            "purchases_api": "Discogs n'expose PAS les achats (commandes ou l'on est acheteur) via l'API: seulement /marketplace/orders cote vendeur."}
    save_json("orders.json", data)
    if not quiet:
        print(f"=== COMMANDES (vendeur) n={len(out)} ===")
        for o in out:
            print(f"#{o['id']} | {o['status']} | {o['buyer']} | {o['total']} {o['currency']} (port {o['shipping']}) | "
                  f"activite {str(o['last_activity'])[:16]} | {'; '.join(o['flags']) or '-'}")
        if not out:
            print("aucune commande vendeur")
        print(data["purchases_api"])
    return data


# ---------------- prix de reference ----------------
def _recent_collection(days=14):
    col = load_json("collection.json") or []
    lim = datetime.now(timezone.utc) - timedelta(days=days)
    res = []
    for it in col:
        try:
            d = datetime.fromisoformat(it.get("date_added"))
        except Exception:
            continue
        if d >= lim:
            res.append(it)
    return res


def cmd_prices(api, args=None, quiet=False) -> dict:
    """Ref de marche par release. Ce que l'API donne vraiment:
    - /marketplace/stats: plus bas prix en vente + nb en vente (pas de mediane)
    - /marketplace/price_suggestions: prix SUGGERES par etat (Discogs, base sur l'historique des ventes) -
      ce n'est pas la mediane de l'historique de ventes, mais c'est la meilleure approximation exposee.
    La mediane/hausse/basse des ventes visible sur le site (Statistics) n'est PAS dans l'API."""
    cache = load_json("prices.json", {}) or {}
    targets = {}
    for w in load_json("wantlist.json") or []:
        bi = w["basic_information"]
        targets[bi["id"]] = ("want", bi)
    for l in (load_json("inventory.json") or {}).get("listings") or []:
        r = l.get("release") or {}
        if r.get("id"):
            targets.setdefault(r["id"], ("inventory", {"title": r.get("title"), "artists": [{"name": r.get("artist")}]}))
    for it in _recent_collection():
        bi = it["basic_information"]
        targets.setdefault(bi["id"], ("recent", bi))
    for rid, _ in [(int(r.get("release_id")), 0) for r in _read_spend() if str(r.get("release_id", "")).isdigit()]:
        targets.setdefault(rid, ("spend", {"title": "", "artists": []}))
    today = datetime.now().strftime("%Y-%m-%d")
    for rid, (kind, bi) in targets.items():
        key = str(rid)
        if cache.get(key, {}).get("date") == today:
            continue
        st = api.get(f"{API}/marketplace/stats/{rid}?curr_abbr=EUR") or {}
        sug = None
        try:
            sug = api.get(f"{API}/marketplace/price_suggestions/{rid}")
        except Exception as e:  # 403 if seller settings missing
            sug = {"_error": str(e)[:80]}
        rel = api.get(f"{API}/releases/{rid}?curr_abbr=EUR") or {}
        vgp = None
        if sug and "_error" not in sug:
            vgp = (sug.get("Very Good Plus (VG+)") or {}).get("value")
            nm = (sug.get("Near Mint (NM or M-)") or {}).get("value")
        else:
            nm = None
        comm = rel.get("community") or {}
        cache[key] = {
            "date": today, "kind": kind,
            "artist": ", ".join(clean_artist(a.get("name", "")) for a in (bi.get("artists") or rel.get("artists") or [])),
            "title": bi.get("title") or rel.get("title"),
            "lowest": (st.get("lowest_price") or {}).get("value"), "num_for_sale": st.get("num_for_sale"),
            "sugg_vgplus": round(vgp, 2) if vgp else None, "sugg_nm": round(nm, 2) if nm else None,
            "sugg_currency": ((sug or {}).get("Near Mint (NM or M-)") or {}).get("currency") if sug and "_error" not in sug else None,
            "sugg_error": (sug or {}).get("_error"),
            "have": comm.get("have"), "want": comm.get("want"),
        }
    save_json("prices.json", cache)
    if not quiet:
        print("rid | type | plus bas | nb | suggestion NM | VG+ | have/want | titre")
        for k, v in cache.items():
            if k in {str(x) for x in targets}:
                print(f"r{k} | {v['kind']} | {v['lowest']} | {v['num_for_sale']} | {v['sugg_nm']} | {v['sugg_vgplus']} | "
                      f"{v['have']}/{v['want']} | {v['artist']} - {v['title']}")
        print("NB: 'suggestion' = prix suggere Discogs (par etat), PAS une mediane de ventes; la mediane du site n'est pas dans l'API.")
    return cache


def reference(p: dict):
    """Reference: plus bas en vente (alternative reelle) si dispo, sinon suggestion Discogs NM
    (les suggestions sont souvent bien au-dessus du marche reel)."""
    if p.get("lowest"):
        return p["lowest"], "plus bas en vente"
    if p.get("sugg_nm"):
        return p["sugg_nm"], "suggestion Discogs NM"
    return None, None


# ---------------- spend ----------------
def _read_spend():
    if not SPEND.exists():
        SPEND.parent.mkdir(parents=True, exist_ok=True)
        with SPEND.open("w", newline="", encoding="utf-8") as f:
            csv.writer(f).writerow(SPEND_COLS)
        return []
    with SPEND.open(newline="", encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def spend_rows(prices=None):
    prices = prices if prices is not None else (load_json("prices.json", {}) or {})
    res = []
    for r in _read_spend():
        try:
            paid = float(r.get("price_eur") or 0)
        except ValueError:
            paid = 0
        p = prices.get(str(r.get("release_id") or "").strip(), {})
        ref, ref_kind = reference(p)
        if ref is None or not paid:
            label = "pas de reference"
        elif paid < ref:
            label = "bonne affaire"
        elif paid > ref * 1.15:
            label = "FOMO"
        else:
            label = "prix marche"
        res.append({**r, "ref": ref, "ref_kind": ref_kind, "label": label})
    return res


def cmd_spend(api, args=None) -> None:
    rows = spend_rows()
    print(f"=== DEPENSES ({SPEND}) n={len(rows)} ===  (comparaison prix hors port)")
    tot = 0.0
    for r in rows:
        try:
            tot += float(r.get("price_eur") or 0) + float(r.get("shipping_eur") or 0)
        except ValueError:
            pass
        print(f"{r['date']} | {r['source']} | {r['artist']} - {r['title']} r{r['release_id']} | {r['price_eur']} EUR "
              f"+ {r['shipping_eur']} port | ref {r['ref']} ({r['ref_kind']}) -> {r['label']}")
    print(f"total port compris: {tot:.2f} EUR")
    if not rows:
        print("ledger vide: ajouter des lignes a data/spend.csv (colonnes: " + ",".join(SPEND_COLS) + ")")


# ---------------- flags inventaire ----------------
def inventory_flags(prices=None):
    prices = prices if prices is not None else (load_json("prices.json", {}) or {})
    res = []
    for l in (load_json("inventory.json") or {}).get("listings") or []:
        rel = l.get("release") or {}
        rid = rel.get("id")
        p = prices.get(str(rid), {})
        ask = (l.get("price") or {}).get("value")
        low = p.get("lowest")
        flags = []
        if rid in KEEP_IDS and l.get("status") in ("For Sale", "Draft"):
            flags.append(f"GARDER decide mais annonce {l.get('status')} - retirer")
        if ask and low and l.get("status") in ("For Sale", "Draft"):
            if ask > low * 1.5:
                flags.append(f"prix tres au-dessus du plus bas (x{ask/low:.1f})")
            elif ask <= low + 0.01 and l.get("status") == "For Sale":
                flags.append("ton annonce est le plancher")
        res.append({"listing_id": l.get("id"), "status": l.get("status"), "rid": rid, "artist": rel.get("artist"),
                    "title": rel.get("title"), "ask": ask, "lowest": low, "sugg_nm": p.get("sugg_nm"),
                    "num_for_sale": p.get("num_for_sale"), "flags": flags})
    return res


def want_rows(prices=None):
    prices = prices if prices is not None else (load_json("prices.json", {}) or {})
    res = []
    for w in load_json("wantlist.json") or []:
        bi = w["basic_information"]
        p = prices.get(str(bi["id"]), {})
        res.append({"rid": bi["id"], "artist": ", ".join(clean_artist(a["name"]) for a in bi.get("artists") or []),
                    "title": bi.get("title"), "lowest": p.get("lowest"), "num_for_sale": p.get("num_for_sale"),
                    "sugg_nm": p.get("sugg_nm")})
    return res


# ---------------- briefing md + notif ----------------
def write_briefing_md(orders: dict, notify=True) -> Path:
    prices = load_json("prices.json", {}) or {}
    inv = inventory_flags(prices)
    sp = spend_rows(prices)
    L = [f"# VinylOps - {datetime.now():%Y-%m-%d %H:%M}", "", "## Commandes a traiter"]
    act = [o for o in orders.get("orders", []) if o["flags"]]
    L += [f"- #{o['id']} {o['buyer']} {o['total']} {o['currency']} - {o['status']} - {'; '.join(o['flags'])}" for o in act] or ["- rien"]
    L += ["", "## Alertes annonces"]
    fl = [i for i in inv if i["flags"]]
    L += [f"- r{i['rid']} {i['artist']} - {i['title']}: {i['status']} {i['ask']} EUR (plus bas {i['lowest']}) - {'; '.join(i['flags'])}" for i in fl] or ["- rien"]
    L += ["", "## Wantlist - plus bas en vente"]
    L += [f"- {w['artist']} - {w['title']}: {w['lowest'] if w['lowest'] is not None else 'aucun'} EUR ({w['num_for_sale']} en vente)" for w in want_rows(prices)]
    L += ["", "## Depenses"]
    L += [f"- {r['date']} {r['artist']} - {r['title']}: {r['price_eur']} EUR vs {r['ref']} -> {r['label']}" for r in sp] or ["- ledger vide (data/spend.csv)"]
    L += ["", "_Ref = plus bas en vente si dispo, sinon prix suggere Discogs NM. Ce n'est pas la mediane des ventes._"]
    out = DATA / "briefing-latest.md"
    out.write_text("\n".join(L) + "\n", encoding="utf-8")
    new = add_notifications(briefing_alerts(orders, inv), toast_it=notify)
    print(f"notifications: {len(new)} nouvelles")
    return out


# ---------------- watch (v2, veille principale) ----------------
WATCH_CFG = ROOT / "config" / "watch.json"
UA_BROWSER = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"


def _fetch(url, referer=None, accept="application/json"):
    h = {"User-Agent": UA_BROWSER, "Accept": accept, "Accept-Language": "fr-FR,fr;q=0.9,en;q=0.8"}
    if referer:
        h["Referer"] = referer
        h["Origin"] = referer.rstrip("/")
    req = urllib.request.Request(url, headers=h)
    with urllib.request.urlopen(req, context=CTX, timeout=30) as r:
        return r.read()


def _fetch_retry(url, referer=None, accept="application/json", waits=(8, 25)):
    last = None
    for w in (0,) + tuple(waits):
        if w:
            time.sleep(w)
        try:
            return _fetch(url, referer, accept)
        except urllib.error.HTTPError as e:
            last = e
            if e.code not in (429, 403, 502, 503, 422):
                raise
    raise last


def _artists():
    try:
        a = json.loads((ROOT / "config" / "artists.json").read_text(encoding="utf-8-sig"))
    except Exception:
        return []
    names = a if isinstance(a, list) else (a.get("watch") or a.get("artists") or [])
    out = []
    for n in names:
        if isinstance(n, dict):
            if n.get("priority") == "closed":
                continue
            n = n.get("name", "")
        if n:
            out.append(str(n).casefold())
    return out


def _read_shopify(src):
    base = src["url"].rstrip("/")
    paths = src.get("paths") or ["/products.json"]
    out = []
    for path in paths:
        sep = "&" if "?" in path else "?"
        try:
            d = json.loads(_fetch_retry(f"{base}{path}{sep}limit={src.get('limit', 50)}", referer=base + "/"))
        except urllib.error.HTTPError as e:
            if e.code == 429 and src.get("atom_fallback"):
                root = ET.fromstring(_fetch(base + src["atom_fallback"], base + "/", "application/atom+xml"))
                ns = {"a": "http://www.w3.org/2005/Atom"}
                for en in root.findall("a:entry", ns):
                    link = en.find("a:link", ns)
                    href = link.get("href") if link is not None else ""
                    pid = (en.findtext("a:id", "", ns).rsplit("/", 1)[-1])
                    out.append({"key": f"{base}#{pid}", "title": en.findtext("a:title", "", ns), "url": href, "type": "", "text": ""})
                continue
            raise
        for p in d.get("products") or []:
            variants = " / ".join(v.get("title", "") for v in p.get("variants") or [])
            body = re.sub(r"<[^>]+>", " ", p.get("body_html") or "")[:1500]
            price = (p.get("variants") or [{}])[0].get("price")
            tags = " ".join(p.get("tags") or []) if isinstance(p.get("tags"), list) else (p.get("tags") or "")
            if src.get("use_tags"):
                body = f"{tags} {body}"
            out.append({"key": f"{base}#{p.get('id')}", "title": p.get("title") or "", "type": p.get("product_type") or "",
                        "url": f"{base}/products/{p.get('handle')}", "text": f"{variants} {body}", "price": price})
    return out


def _read_reddit(src):
    sub = src["subreddit"]
    posts, mode = [], None
    try:
        d = json.loads(_fetch_retry(f"https://arctic-shift.photon-reddit.com/api/posts/search?subreddit={sub}&limit=50&sort=desc", waits=(10,)))
        for p in d.get("data") or []:
            posts.append({"id": p.get("id"), "title": p.get("title") or "", "flair": p.get("link_flair_text") or "",
                          "url": p.get("url") or "", "permalink": "https://www.reddit.com" + (p.get("permalink") or f"/comments/{p.get('id')}"),
                          "text": (p.get("selftext") or "")[:1500]})
        mode = "arctic"
    except Exception as e:
        mode = f"arctic KO ({str(e)[:40]})"
    try:
        raw = _fetch_retry(f"https://www.reddit.com/r/{sub}/new/.rss", accept="application/atom+xml", waits=(10, 30))
        ns = {"a": "http://www.w3.org/2005/Atom"}
        have = {p["id"] for p in posts}
        for en in ET.fromstring(raw).findall("a:entry", ns):
            pid = en.findtext("a:id", "", ns).replace("t3_", "")
            if pid in have:
                continue
            link = en.find("a:link", ns)
            content = en.findtext("a:content", "", ns)
            hrefs = [h for h in re.findall(r'href="([^"]+)"', content) if "reddit.com" not in h]
            cat = en.find("a:category", ns)
            posts.append({"id": pid, "title": en.findtext("a:title", "", ns), "flair": cat.get("label", "") if cat is not None else "",
                          "url": hrefs[0] if hrefs else "", "permalink": link.get("href") if link is not None else "",
                          "text": re.sub(r"<[^>]+>", " ", content)[:1500]})
        mode += "+rss"
    except Exception as e:
        if not posts:
            raise
        mode += f"; rss KO ({str(e)[:40]})"
    skip = re.compile(src.get("skip_flair") or r"(?!x)x", re.I)
    need = re.compile(src.get("require") or ".", re.I)
    out = []
    for p in posts:
        if skip.search(p["flair"]) or skip.search(p["title"]):
            continue
        if not need.search(f"{p['title']} {p['flair']}"):
            continue
        outbound = p["url"] if p["url"] and "reddit.com" not in p["url"] and "redd.it" not in p["url"] else ""
        out.append({"key": f"reddit:{p['id']}", "title": p["title"], "type": p["flair"], "url": p["permalink"],
                    "outbound": outbound, "text": p["flair"]})
    return out, mode


def cmd_watch(api=None, args=None) -> None:
    cfg = json.loads(WATCH_CFG.read_text(encoding="utf-8-sig"))
    inc = re.compile("|".join(cfg["include"]), re.I)
    exc = re.compile("|".join(cfg["exclude"]), re.I)
    arts = _artists()
    pri = re.compile("|".join(cfg.get("priority") or ["(?!x)x"]), re.I)
    seen_p = RAW / "watch_seen.json"
    seen = set(json.loads(seen_p.read_text(encoding="utf-8-sig"))) if seen_p.exists() else set()
    prime = getattr(args, "prime", False) or not seen
    now = datetime.now()
    status, items = {}, []
    for src in cfg["sources"]:
        name = src["name"]
        try:
            if src["kind"] == "reddit":
                got, mode = _read_reddit(src)
            else:
                got, mode = _read_shopify(src), "json"
            for g in got:
                g["src"] = name
                g["always"] = src.get("always_flag")
            items += got
            status[name] = f"ok ({mode}, {len(got)})"
        except Exception as e:
            status[name] = f"ECHEC {str(e)[:70]}"
    hits = []
    for it in items:
        if it["key"] in seen:
            continue
        seen.add(it["key"])
        if exc.search(f"{it['title']} {it.get('type', '')}"):
            continue
        blob = f"{it['title']} {it.get('text', '')}"
        artist = next((a for a in arts if re.search(r"(?<!\w)" + re.escape(a) + r"(?!\w)", it["title"].casefold())), None)
        m = inc.search(blob)
        pm = pri.search(blob)
        always = it.get("always") and re.search(it["always"], f"{it['title']} {it.get('type', '')}", re.I)
        if m or artist or pm or always:
            why = f"artiste suivi ({artist})" if artist else (f"prioritaire: {pm.group(0)}" if pm else (m.group(0) if m else "nouveauté vinyle " + it["src"]))
            hits.append({**it, "artist": bool(artist or pm or always), "why": why})
    seen_p.write_text(json.dumps(sorted(seen)), encoding="utf-8")
    save_json("watch_state.json", {"last_run": now.isoformat(timespec="minutes"), "status": status, "prime": prime})
    for k, v in status.items():
        print(f"  {k}: {v}")
    if prime:
        print(f"passage prime (silencieux): {len(seen)} cles memorisees, {len(hits)} auraient ete signales")
        return
    if hits:
        hits.sort(key=lambda h: not h["artist"])
        def line(h):
            ext = f" · [produit]({h['outbound']})" if h.get("outbound") else ""
            return f"- {now:%H:%M} {'**ARTISTE** ' if h['artist'] else ''}[{h['title']}]({h['url']}){ext} — {h['src']} — {h['why']}"
        L = [line(h) for h in hits]
        out = DATA / "watch-latest.md"
        old = out.read_text(encoding="utf-8") if out.exists() else ""
        out.write_text(f"# Veille sorties - {now:%Y-%m-%d %H:%M}\n\n" + "\n".join(L) + "\n\n" + old[:20000], encoding="utf-8")
        dig = DATA / f"watch-digest-{now:%Y%m%d}.md"
        if not dig.exists():
            dig.write_text(f"# Digest veille vinyle {now:%d/%m/%Y} (pour revue IA quotidienne)\n\n", encoding="utf-8")
        with dig.open("a", encoding="utf-8") as f:
            f.write("\n".join(L) + "\n")
        add_notifications([{"key": "watch:" + h["key"], "level": "A TRAITER" if h["artist"] else "INFO", "source": "Veille " + h["src"],
                            "title": h["title"], "detail": h["why"] + (f" · lien produit: {h['outbound']}" if h.get("outbound") else ""),
                            "url": h.get("outbound") or h["url"]} for h in hits])
    print(f"watch: {len(items)} items lus, {len(hits)} nouveaux hits")


# ---------------- notifications (historique + page) ----------------
NOTIF_JSON = DATA / "notifications.json"
NOTIF_HTML = DATA / "notifications.html"
LEVELS = ["URGENT", "A TRAITER", "INFO"]
DG = "https://www.discogs.com"


def _load_notifs() -> list:
    if NOTIF_JSON.exists():
        try:
            return json.loads(NOTIF_JSON.read_text(encoding="utf-8-sig"))
        except Exception:
            return []
    return []


def add_notifications(alerts: list, toast_it=True) -> list:
    """alerts: dicts with key, level, source, title, detail, url. Dedup by key, 60 days. Returns new ones."""
    hist = _load_notifs()
    known = {h["key"] for h in hist}
    now = datetime.now().isoformat(timespec="minutes")
    new = []
    for a in alerts:
        if a["key"] in known:
            continue
        known.add(a["key"])
        a = {**a, "ts": now}
        hist.append(a)
        new.append(a)
    lim = (datetime.now() - timedelta(days=60)).isoformat(timespec="minutes")
    hist = [h for h in hist if h.get("ts", "") >= lim]
    hist.sort(key=lambda h: h["ts"], reverse=True)
    NOTIF_JSON.write_text(json.dumps(hist, ensure_ascii=False, indent=1), encoding="utf-8")
    write_notifications_html(hist)
    try:
        push_ntfy(new)
    except Exception as e:  # never break
        print("ntfy erreur:", e)
    if toast_it and new:
        c = {l: sum(1 for n in new if n["level"] == l) for l in LEVELS}
        body = f"{c['URGENT']} URGENT, {c['A TRAITER']} à traiter, {c['INFO']} info. Clique ou ouvre « VinylOps Notifications » sur le Bureau."
        print("toast:", toast("VinylOps : nouvelles alertes", body, NOTIF_HTML))
    return new


def _esc(s) -> str:
    return (str(s or "")).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def write_notifications_html(hist=None) -> Path:
    hist = hist if hist is not None else _load_notifs()
    c = {l: sum(1 for n in hist if n["level"] == l) for l in LEVELS}
    cls = {"URGENT": "u", "A TRAITER": "t", "INFO": "i"}
    lab = {"URGENT": "URGENT", "A TRAITER": "À TRAITER", "INFO": "INFO"}
    rows = []
    for n in hist:
        link = f'<a href="{_esc(n.get("url"))}" target="_blank">ouvrir ↗</a>' if n.get("url") else ""
        rows.append(f'<div class="card {cls[n["level"]]}" data-l="{cls[n["level"]]}"><span class="b {cls[n["level"]]}">{lab[n["level"]]}</span>'
                    f'<div><div class="t">{_esc(n["title"])}</div><div class="s">{_esc(n.get("detail"))} · {_esc(n.get("source"))} · {_esc(n["ts"].replace("T", " "))}</div></div>{link}</div>')
    html = f"""<!DOCTYPE html><html lang="fr"><head><meta charset="utf-8"/><meta name="viewport" content="width=device-width, initial-scale=1"/>
<title>Notifications · VinylOps</title><style>
body{{background:#f3efe6;color:#1c1914;font:15px/1.45 system-ui,sans-serif;margin:0;padding:28px 20px 80px}}
.wrap{{max-width:860px;margin:0 auto}} h1{{font-size:30px;margin:4px 0 6px}} a{{color:#2f4fd1}}
.top{{display:flex;gap:10px;flex-wrap:wrap;margin:10px 0 22px}} .top button{{border:1px solid #e6dfd2;background:#fff;border-radius:99px;padding:7px 12px;font-weight:600;cursor:pointer}}
.card{{background:#fffcf7;border:1px solid #e6dfd2;border-left:6px solid #ccc;border-radius:14px;padding:12px 14px;margin:0 0 9px;display:grid;grid-template-columns:auto 1fr auto;gap:12px;align-items:center}}
.card.u{{border-left-color:#c23b2e}} .card.t{{border-left-color:#b86a00}} .card.i{{border-left-color:#6b8fb0}}
.b{{font-size:11px;font-weight:800;padding:5px 9px;border-radius:99px;white-space:nowrap}} .b.u{{background:#ffd9d4;color:#c23b2e}} .b.t{{background:#ffe9c2;color:#b86a00}} .b.i{{background:#e4ecf5;color:#3c5f80}}
.t{{font-weight:700}} .s{{color:#6b6458;font-size:13px}}
</style></head><body><div class="wrap">
<div style="color:#6b6458;font-size:12px;letter-spacing:.15em">VINYLOPS · MIS À JOUR {datetime.now():%d/%m/%Y %H:%M}</div>
<h1>Notifications</h1><a href="desk.html">← Retour au desk</a> · <a href="briefing-latest.md">briefing-latest.md</a> · <a href="watch-latest.md">watch-latest.md</a>
<div class="top"><button onclick="f('')">Tout ({len(hist)})</button><button onclick="f('u')">URGENT ({c['URGENT']})</button>
<button onclick="f('t')">À TRAITER ({c['A TRAITER']})</button><button onclick="f('i')">INFO ({c['INFO']})</button></div>
{''.join(rows) or '<p>Aucune alerte.</p>'}
<p class="s">Historique 60 jours, une alerte par clé (pas de doublon). Échéance &lt;48h : non détectée automatiquement (Discogs ne donne pas de date limite).</p>
</div><script>function f(l){{document.querySelectorAll('.card').forEach(c=>c.style.display=(!l||c.dataset.l===l)?'':'none')}}</script></body></html>"""
    NOTIF_HTML.write_text(html, encoding="utf-8")
    return NOTIF_HTML


def briefing_alerts(orders: dict, inv: list) -> list:
    al = []
    for o in orders.get("orders", []):
        url = f"{DG}/sell/order/{o['id']}"
        who = f"#{o['id']} · {o['buyer']} · {o['total']} {o['currency']}"
        for f in o["flags"]:
            if f == "nouveau message acheteur":
                al.append({"key": f"msg:{o['id']}:{o.get('last_buyer_msg')}", "level": "URGENT", "source": "Discogs commande",
                           "title": f"Nouveau message acheteur {who}", "detail": o["status"], "url": url})
            elif f == "payee, a expedier":
                al.append({"key": f"ship:{o['id']}", "level": "URGENT", "source": "Discogs commande",
                           "title": f"Commande payée à expédier {who}", "detail": o["status"], "url": url})
            else:
                al.append({"key": f"order:{o['id']}:{o['status']}", "level": "A TRAITER", "source": "Discogs commande",
                           "title": f"Commande à suivre {who}", "detail": f, "url": url})
    for i in inv:
        url = f"{DG}/sell/item/{i['listing_id']}" if i.get("listing_id") else f"{DG}/release/{i['rid']}"
        name = f"{i['artist']} – {i['title']}"
        for f in i["flags"]:
            if f.startswith("GARDER"):
                lvl, k = "A TRAITER", f"keep:{i['listing_id']}:{i['status']}"
                title = f"À GARDER mais annonce {i['status']} : {name}"
            elif f.startswith("prix tres"):
                lvl, k = "A TRAITER", f"high:{i['listing_id']}:{i['ask']}:{i['lowest']}"
                title = f"Prix très au-dessus du plus bas : {name}"
            else:
                lvl, k = "INFO", f"floor:{i['listing_id']}:{i['ask']}"
                title = f"Ton annonce est le plancher : {name}"
            al.append({"key": k, "level": lvl, "source": "Discogs annonce", "title": title,
                       "detail": f"{i['status']} {i['ask']} € · plus bas {i['lowest']} € · {f}", "url": url})
    return al


# ---------------- push iPhone (ntfy.sh) ----------------
NOTIFY_CFG = ROOT / "config" / "notify.json"
_LVL_MAP = {"URGENT": "URGENT", "À TRAITER": "A TRAITER", "A TRAITER": "A TRAITER"}


def _ntfy_cfg():
    if not NOTIFY_CFG.exists():
        return None
    return json.loads(NOTIFY_CFG.read_text(encoding="utf-8-sig"))


def ntfy_send(title, message, priority=3, tags=None, click=None) -> int:
    cfg = _ntfy_cfg()
    if not cfg:
        return 0
    payload = {"topic": cfg["topic"], "title": title[:250], "message": message[:3500], "priority": priority,
               "tags": tags or []}
    if click:
        payload["click"] = click
    req = urllib.request.Request(cfg.get("server", "https://ntfy.sh").rstrip("/"), data=json.dumps(payload).encode("utf-8"),
                                 headers={"Content-Type": "application/json", "User-Agent": "VinylOps/1.0"}, method="POST")
    with urllib.request.urlopen(req, context=CTX, timeout=20) as r:
        return r.status


def push_ntfy(new: list) -> None:
    cfg = _ntfy_cfg()
    if not cfg or not new:
        return
    levels = {_LVL_MAP.get(l, l) for l in cfg.get("levels", ["URGENT", "A TRAITER"])}
    todo = [n for n in new if n["level"] in levels]
    if not todo:
        return
    log = DATA / "logs" / f"ntfy-{datetime.now():%Y%m%d}.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    maxn = int(cfg.get("max_per_run", 10))

    def tag(n):
        src = n.get("source", "")
        if n["level"] == "URGENT":
            return ["rotating_light", "package"] if "commande" in src else ["rotating_light"]
        if src.startswith("Veille"):
            return ["cd", "new"]
        return ["moneybag", "warning"]

    def lg(msg):
        with log.open("a", encoding="utf-8") as f:
            f.write(f"{datetime.now():%H:%M:%S} {msg}\n")

    if len(todo) > maxn:
        u = sum(1 for n in todo if n["level"] == "URGENT")
        lines = [f"[{'URGENT' if n['level']=='URGENT' else 'À TRAITER'}] {n['title']}" for n in todo[:25]]
        try:
            st = ntfy_send(f"VinylOps : {len(todo)} alertes ({u} urgentes)", "\n".join(lines), 5 if u else 4, ["bell"])
            lg(f"groupé {len(todo)} -> {st}")
        except Exception as e:
            lg(f"groupé ECHEC {e}")
        return
    for n in todo:
        try:
            st = ntfy_send(n["title"], (n.get("detail") or "") + f"\n{n.get('source','')}", 5 if n["level"] == "URGENT" else 4,
                           tag(n), n.get("url"))
            lg(f"{n['key']} -> {st}")
        except Exception as e:
            lg(f"{n['key']} ECHEC {e}")


def cmd_notify_test(api=None, args=None) -> None:
    st = ntfy_send("VinylOps : test", "Push de test depuis VinylOps. Les alertes URGENT et À TRAITER arriveront ici. 🎶",
                   4, ["white_check_mark", "cd"], "https://www.discogs.com/sell/orders")
    print(f"ntfy HTTP {st}")


def spend_summary(prices=None) -> dict:
    """Totaux mois / 30 j / 90 j par boutique (prix + port), liste, precommandes."""
    rows = spend_rows(prices)
    now = datetime.now()
    def amt(r):
        try:
            return float(r.get("price_eur") or 0) + float(r.get("shipping_eur") or 0)
        except ValueError:
            return 0.0
    def d(r):
        try:
            return datetime.strptime(r.get("date", "")[:10], "%Y-%m-%d")
        except ValueError:
            return None
    out = {}
    for name, test in (("mois", lambda x: x.year == now.year and x.month == now.month),
                       ("30j", lambda x: (now - x).days <= 30), ("90j", lambda x: (now - x).days <= 90)):
        by = {}
        n = 0
        for r in rows:
            x = d(r)
            a = amt(r)
            if x and test(x) and a:
                by[r["source"]] = round(by.get(r["source"], 0) + a, 2)
                n += 1
        out[name] = {"total": round(sum(by.values()), 2), "n": n,
                     "par_boutique": sorted(by.items(), key=lambda kv: -kv[1])}
    pre = [r for r in rows if r.get("status") == "précommande"]
    pre.sort(key=lambda r: r.get("release_date") or "9999")
    return {"totaux": out, "rows": rows, "precommandes": pre,
            "retards": [r for r in rows if r.get("status") == "retard"],
            "note": "Montants lus dans les mails (prix + port/taxes). Devises étrangères converties au taux indicatif noté. Lignes sans montant exclues des totaux."}
