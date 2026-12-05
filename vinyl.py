#!/usr/bin/env python3
"""VinylOps — Discogs-backed collection desk.

Stdlib only. Token lives in .env (never print it).
Rate limit: authenticated Discogs is 60 req/min; we stay under 50.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
RAW = ROOT / "data" / "raw"
REPORTS = ROOT / "data" / "reports"
CTX = ssl.create_default_context()

ARTIST_NUM = re.compile(r"\s*\(\d+\)\s*$")


def load_env() -> dict:
    env = {}
    path = ROOT / ".env"
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip().strip('"').strip("'")
    username = os.environ.get("DISCOGS_USERNAME") or env.get("DISCOGS_USERNAME")
    if not username:
        sys.exit("Missing DISCOGS_USERNAME (set it in .env or the environment)")
    env["DISCOGS_USERNAME"] = username
    env.setdefault(
        "DISCOGS_USER_AGENT",
        os.environ.get("DISCOGS_USER_AGENT", "VinylOps/1.0 +https://github.com/anthonycayerac-dev/vinyl-ops"),
    )
    token = os.environ.get("DISCOGS_TOKEN") or env.get("DISCOGS_TOKEN")
    if not token:
        sys.exit("Missing DISCOGS_TOKEN in .env")
    env["DISCOGS_TOKEN"] = token
    return env


def clean_artist(name: str) -> str:
    return ARTIST_NUM.sub("", name or "").strip()


def pressage(formats: list | None) -> str:
    bits = []
    for fmt in formats or []:
        bits.extend(fmt.get("descriptions") or [])
        if fmt.get("text"):
            bits.append(fmt["text"])
    return " | ".join(bits)


def load_json(name: str, default=None):
    path = RAW / name
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def save_json(name: str, data) -> Path:
    RAW.mkdir(parents=True, exist_ok=True)
    path = RAW / name
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2 if isinstance(data, dict) else None), encoding="utf-8")
    return path


class Discogs:
    def __init__(self, env: dict):
        self.token = env["DISCOGS_TOKEN"]
        self.ua = env["DISCOGS_USER_AGENT"]
        self.user = env["DISCOGS_USERNAME"]
        self.min_interval = 1.15
        self._last = 0.0

    def _sleep(self) -> None:
        wait = self.min_interval - (time.monotonic() - self._last)
        if wait > 0:
            time.sleep(wait)

    def get(self, url: str):
        self._sleep()
        req = urllib.request.Request(
            url,
            headers={"Authorization": f"Discogs token={self.token}", "User-Agent": self.ua},
        )
        for attempt in range(6):
            try:
                with urllib.request.urlopen(req, context=CTX, timeout=45) as r:
                    self._last = time.monotonic()
                    return json.loads(r.read().decode())
            except urllib.error.HTTPError as e:
                self._last = time.monotonic()
                if e.code == 429:
                    time.sleep(15 * (attempt + 1))
                    continue
                if e.code == 404:
                    return None
                raise
        raise RuntimeError(f"rate-limited: {url}")

    def paginate(self, url: str, key: str) -> list:
        items = []
        page = 1
        parsed = urllib.parse.urlparse(url)
        qs = urllib.parse.parse_qs(parsed.query)
        while True:
            qs["page"] = [str(page)]
            qs.setdefault("per_page", ["100"])
            u = urllib.parse.urlunparse(parsed._replace(query=urllib.parse.urlencode(qs, doseq=True)))
            data = self.get(u)
            if not data:
                break
            items.extend(data.get(key) or [])
            pages = (data.get("pagination") or {}).get("pages", 1)
            print(f"  {key} page {page}/{pages}", file=sys.stderr)
            if page >= pages:
                break
            page += 1
        return items


def collection_items() -> list:
    col = load_json("collection.json")
    if col is None:
        sys.exit("No collection.json — run: python vinyl.py sync")
    return col


def index_collection(col: list) -> dict:
    by_release = defaultdict(list)
    by_master = defaultdict(list)
    by_artist = defaultdict(list)
    for item in col:
        bi = item.get("basic_information") or {}
        rid = bi.get("id")
        mid = bi.get("master_id") or 0
        arts = [clean_artist(a.get("name", "")) for a in bi.get("artists") or []]
        rec = {
            "instance_id": item.get("instance_id"),
            "release_id": rid,
            "master_id": mid,
            "title": bi.get("title"),
            "year": bi.get("year"),
            "artists": arts,
            "pressage": pressage(bi.get("formats")),
            "date_added": item.get("date_added"),
        }
        if rid:
            by_release[rid].append(rec)
        if mid:
            by_master[mid].append(rec)
        if arts:
            by_artist[arts[0].casefold()].append(rec)
    return {"release": by_release, "master": by_master, "artist": by_artist}


def cmd_sync(api: Discogs, args) -> None:
    RAW.mkdir(parents=True, exist_ok=True)
    user = api.user
    print("identity + profile + value + folders + fields")
    save_json("identity.json", api.get("https://api.discogs.com/oauth/identity"))
    save_json("profile.json", api.get(f"https://api.discogs.com/users/{user}"))
    save_json("value.json", api.get(f"https://api.discogs.com/users/{user}/collection/value"))
    save_json("folders.json", api.get(f"https://api.discogs.com/users/{user}/collection/folders"))
    save_json("fields.json", api.get(f"https://api.discogs.com/users/{user}/collection/fields"))
    print("wantlist")
    wants = api.paginate(f"https://api.discogs.com/users/{user}/wants?per_page=100", "wants")
    save_json("wantlist.json", wants)
    print("inventory")
    inv = api.get(f"https://api.discogs.com/users/{user}/inventory?per_page=100")
    save_json("inventory.json", inv)
    if not getattr(args, "skip_collection", False):
        print("collection")
        col = api.paginate(
            f"https://api.discogs.com/users/{user}/collection/folders/0/releases?per_page=100&sort=added&sort_order=desc",
            "releases",
        )
        save_json("collection.json", col)
        print(f"collection n={len(col)}")
    print("sync ok")


def cmd_market(api: Discogs, args) -> None:
    wants = load_json("wantlist.json") or []
    inv = load_json("inventory.json") or {}
    rows = []
    print("=== WANTLIST ===")
    for w in wants:
        bi = w["basic_information"]
        rid = bi["id"]
        st = api.get(f"https://api.discogs.com/marketplace/stats/{rid}?curr_abbr=EUR") or {}
        low = (st.get("lowest_price") or {}).get("value")
        n = st.get("num_for_sale")
        arts = ", ".join(clean_artist(a["name"]) for a in bi.get("artists") or [])
        title = bi["title"]
        if len(title) > 60:
            title = title[:57] + "..."
        print(f"WANT | {n} fs | {low} EUR | {arts} — {title} r{rid}")
        rows.append({"kind": "want", "id": rid, "artist": arts, "title": bi["title"], "num_for_sale": n, "lowest": low})
    print("\n=== INVENTORY vs LOWEST ===")
    for l in inv.get("listings") or []:
        rel = l.get("release") or {}
        rid = rel.get("id")
        if not rid:
            continue
        st = api.get(f"https://api.discogs.com/marketplace/stats/{rid}?curr_abbr=EUR") or {}
        low = (st.get("lowest_price") or {}).get("value")
        n = st.get("num_for_sale")
        ask = (l.get("price") or {}).get("value")
        delta = round(ask - low, 2) if ask is not None and low is not None else None
        print(
            f"{l.get('status')} | ask {ask} vs low {low} (Δ {delta}) | {n} fs | "
            f"{rel.get('artist')} — {rel.get('title')} r{rid}"
        )
        rows.append(
            {
                "kind": "inventory",
                "id": rid,
                "artist": rel.get("artist"),
                "title": rel.get("title"),
                "ask": ask,
                "lowest": low,
                "delta_vs_lowest": delta,
                "num_for_sale": n,
                "status": l.get("status"),
            }
        )
    save_json("market_watch.json", rows)
    print("market ok")


def cmd_owned(args) -> None:
    idx = index_collection(collection_items())
    q = " ".join(args.query).strip()
    if q.isdigit():
        rid = int(q)
        hits = idx["release"].get(rid) or []
        if not hits:
            # try as master
            hits = idx["master"].get(rid) or []
            kind = "master"
        else:
            kind = "release"
        if not hits:
            print(f"NOT IN COLLECTION  {kind} {rid}")
            return
        print(f"OWNED {len(hits)}x  {kind} {rid}")
        for h in hits:
            print(f"  {', '.join(h['artists'])} — {h['title']} ({h['year']}) r{h['release_id']}  [{h['pressage']}]")
        return
    key = q.casefold()
    hits = []
    for art, recs in idx["artist"].items():
        if key in art:
            hits.extend(recs)
    # title search fallback
    if not hits:
        for recs in idx["release"].values():
            for h in recs:
                if key in (h["title"] or "").casefold():
                    hits.append(h)
    print(f"{len(hits)} copies matching {q!r}")
    for h in hits[:80]:
        print(f"  {', '.join(h['artists'])} — {h['title']} ({h['year']}) r{h['release_id']}  [{h['pressage']}]")
    if len(hits) > 80:
        print(f"  … {len(hits) - 80} more")


def cmd_check(api: Discogs, args) -> None:
    rid = int(args.release_id)
    col = collection_items()
    idx = index_collection(col)
    owned = idx["release"].get(rid) or []
    rel = api.get(f"https://api.discogs.com/releases/{rid}?curr_abbr=EUR")
    if not rel:
        print(f"release {rid} not found")
        return
    arts = ", ".join(clean_artist(a["name"]) for a in rel.get("artists") or [])
    mid = rel.get("master_id") or 0
    master_owned = idx["master"].get(mid) or [] if mid else []
    st = api.get(f"https://api.discogs.com/marketplace/stats/{rid}?curr_abbr=EUR") or {}
    listings = api.get(
        f"https://api.discogs.com/marketplace/listings/{rid}?curr_abbr=EUR&per_page=10&sort=price&sort_order=asc"
    ) or {}
    comm = rel.get("community") or {}
    have, want = comm.get("have"), comm.get("want")
    ratio = round(want / have, 2) if have else None
    print(f"{arts} — {rel.get('title')} ({rel.get('year')})")
    print(f"https://www.discogs.com/release/{rid}")
    print(f"pressage: {pressage(rel.get('formats'))}")
    print(f"country/label: {rel.get('country')} / {', '.join(l.get('name','') for l in (rel.get('labels') or [])[:3])}")
    print(f"owned this release: {len(owned)}  |  owned this master: {len(master_owned)}")
    if master_owned:
        for h in master_owned:
            mark = "THIS" if h["release_id"] == rid else "var"
            print(f"  [{mark}] r{h['release_id']} {h['pressage']}")
    print(f"community have={have} want={want} W/H={ratio}")
    low = (st.get("lowest_price") or {}).get("value")
    print(f"marketplace: {st.get('num_for_sale')} for sale, lowest {low} EUR")
    sell_url = f"https://www.discogs.com/sell/release/{rid}"
    print(f"listings page (fetch live; API has no public list-by-release): {sell_url}")
    rows = listings.get("listings") or []
    if rows:
        print("cheapest listings (Discogs, not verified sleeve photos):")
        for l in rows[:8]:
            ships = (l.get("shipping_price") or {}).get("value")
            loc = (l.get("seller") or {}).get("username")
            ships_from = l.get("ships_from")
            print(
                f"  {l.get('price',{}).get('value')} {l.get('price',{}).get('currency')} "
                f"+ship {ships} | {l.get('condition')} / sleeve {l.get('sleeve_condition')} | "
                f"{ships_from} @{loc}"
            )
    print("\nLIVE RETAIL: this command does not fetch FNAC/HHV/etc. Open product pages before any go/no-go.")
    print("INTENT default = collection. Ask if this is a flip.")


def cmd_report(args) -> None:
    col = collection_items()
    profile = load_json("profile.json") or {}
    value = load_json("value.json") or {}
    wants = load_json("wantlist.json") or []
    inv = load_json("inventory.json") or {}
    artists = Counter()
    decades = Counter()
    added_month = Counter()
    master_n = defaultdict(list)
    release_n = defaultdict(int)
    limited = 0
    for item in col:
        bi = item.get("basic_information") or {}
        arts = [clean_artist(a.get("name", "")) for a in bi.get("artists") or []]
        primary = arts[0] if arts else "?"
        artists[primary] += 1
        year = bi.get("year") or 0
        if year:
            decades[f"{(year // 10) * 10}s"] += 1
        added_month[(item.get("date_added") or "")[:7]] += 1
        if bi.get("master_id"):
            master_n[bi["master_id"]].append((primary, bi.get("title"), bi.get("id")))
        if bi.get("id"):
            release_n[bi["id"]] += 1
        txt = pressage(bi.get("formats"))
        if re.search(r"limit|number|sign|color|colour|splatter|marble|picture disc|zoetrope|test press", txt, re.I):
            limited += 1
    dups = {k: v for k, v in release_n.items() if v > 1}
    multi = {k: v for k, v in master_n.items() if len(v) >= 3}
    REPORTS.mkdir(parents=True, exist_ok=True)
    lines = []
    w = lines.append
    w(f"# VinylOps report — {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}")
    w("")
    w("## Snapshot Discogs (live at last sync)")
    w(f"- User: {profile.get('username')} — {profile.get('name')}")
    w(f"- Collection: **{len(col)}** items / **{len(artists)}** primary artists")
    w(f"- Wantlist: {len(wants)}")
    w(f"- Marketplace inventory: {len(inv.get('listings') or [])} listings ({profile.get('num_for_sale')} for sale)")
    w(f"- Discogs collection/value: min {value.get('minimum')} · median {value.get('median')} · max {value.get('maximum')}")
    w("- This is Discogs' own condition-based band, not Collection Report / VinylBox.")
    w("")
    w("## Holdings ≠ taste")
    w("Top by **count** (inventory fact, not hunt ranking):")
    for name, n in artists.most_common(15):
        w(f"- {n} — {name}")
    w("")
    w("Core-taste counts (from config intent, not this ranking): run `python vinyl.py owned \"Artist Name\"` etc.")
    w("")
    w("## Shape")
    w(f"- Decades: {', '.join(f'{k} {v}' for k, v in sorted(decades.items()))}")
    w(f"- Limited/color/signed/picture heuristic: {limited} ({round(100*limited/len(col),1)}%)")
    w(f"- Exact duplicate release_id: {len(dups)} titles, {sum(v-1 for v in dups.values())} extra copies")
    w(f"- Masters with 3+ variants: {len(multi)}")
    w("")
    w("### Multi-variant masters")
    for mid, copies in sorted(multi.items(), key=lambda kv: -len(kv[1]))[:12]:
        w(f"- {len(copies)}x {copies[0][0]} — {copies[0][1]}")
    w("")
    w("## Pace (adds by month, last 12)")
    for m, n in sorted(added_month.items())[-12:]:
        w(f"- {m}: {n}")
    w("")
    w("## Last 20 added")
    for item in col[:20]:
        bi = item.get("basic_information") or {}
        arts = ", ".join(clean_artist(a.get("name", "")) for a in bi.get("artists") or [])
        title = bi.get("title") or ""
        if len(title) > 70:
            title = title[:67] + "..."
        w(f"- {str(item.get('date_added',''))[:10]} — {arts} / {title} ({bi.get('year')}) r{bi.get('id')}")
    w("")
    w("## Wantlist")
    for item in wants:
        bi = item["basic_information"]
        arts = ", ".join(clean_artist(a["name"]) for a in bi.get("artists") or [])
        title = bi.get("title") or ""
        if len(title) > 70:
            title = title[:67] + "..."
        w(f"- {item['date_added'][:10]} — {arts} / {title} r{bi['id']}")
    w("")
    w("## Inventory")
    for l in inv.get("listings") or []:
        rel = l.get("release") or {}
        price = l.get("price") or {}
        w(
            f"- {l.get('status')} — {rel.get('artist')} / {rel.get('title')} — "
            f"{price.get('value')} {price.get('currency')} — r{rel.get('id')}"
        )
    text = "\n".join(lines) + "\n"
    out = REPORTS / f"report-{datetime.now().strftime('%Y-%m-%d')}.md"
    out.write_text(text, encoding="utf-8")
    print(text)
    print(f"wrote {out}", file=sys.stderr)


def cmd_briefing(api: Discogs, args) -> None:
    cmd_sync(api, argparse.Namespace(skip_collection=False))
    cmd_market(api, args)
    cmd_report(args)
    import ops
    for name, fn in (("orders", lambda: ops.cmd_orders(api, args, quiet=True)), ("prices", lambda: ops.cmd_prices(api, args, quiet=True))):
        try:
            res = fn()
            if name == "orders":
                orders = res
        except Exception as e:  # keep briefing alive
            print(f"{name} failed: {e}", file=sys.stderr)
            if name == "orders":
                orders = load_json("orders.json", {}) or {}
    print("briefing md", ops.write_briefing_md(orders))
    from desk import write_desk
    print("desk", write_desk())


def main() -> None:
    env = load_env()
    p = argparse.ArgumentParser(prog="vinyl.py", description="VinylOps desk")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("sync", help="Pull Discogs collection, wantlist, inventory, value")
    s.add_argument("--skip-collection", action="store_true")
    sub.add_parser("report", help="Holdings report from last sync (no API)")
    sub.add_parser("market", help="Marketplace stats for wantlist + inventory")
    o = sub.add_parser("owned", help="Do I already have this artist / title / release id?")
    o.add_argument("query", nargs="+")
    c = sub.add_parser("check", help="Live Discogs check of one release_id")
    c.add_argument("release_id")
    sub.add_parser("briefing", help="sync + market + report (daily)")
    sub.add_parser("desk", help="Living HTML desk (covers, hunt, stock, artist radar)")

    sub.add_parser("orders", help="Commandes vendeur Discogs + messages, flags a traiter")
    sub.add_parser("prices", help="Reference de prix (plus bas + suggestion Discogs) wantlist/inventaire/ajouts 14j")
    sub.add_parser("spend", help="Ledger data/spend.csv vs reference: bonne affaire / prix marche / FOMO")
    wa = sub.add_parser("watch", help="Veille sorties v1 (Reddit RSS + Shopify), toast si nouveau")
    wa.add_argument("--all", action="store_true", help="(compat, toutes les sources sont lues a chaque passage)")
    wa.add_argument("--prime", action="store_true", help="passage silencieux: tout marquer comme vu")

    sub.add_parser("notify-test", help="Envoie un push de test ntfy (iPhone)")

    cv = sub.add_parser("collection-valo", help="Valorise le sheet Collection (Discogs) et ecrit les colonnes valeur")
    cv.add_argument("--csv"); cv.add_argument("--dry-run", action="store_true"); cv.add_argument("--limit", type=int, default=0)
    osy = sub.add_parser("orders-sync", help="Rapproche le sheet Suivi de commandes (statuts, delais)")
    osy.add_argument("--csv"); osy.add_argument("--dry-run", action="store_true")

    args = p.parse_args()
    if args.cmd == "notify-test":
        import ops
        ops.cmd_notify_test()
        return
    if args.cmd == "watch":
        import ops
        ops.cmd_watch(None, args)
        return
    if args.cmd == "report":
        cmd_report(args)
        return
    if args.cmd == "owned":
        cmd_owned(args)
        return
    if args.cmd == "desk":
        from desk import write_desk
        path = write_desk()
        print(path)
        return
    api = Discogs(env)
    if args.cmd == "sync":
        cmd_sync(api, args)
    elif args.cmd == "market":
        cmd_market(api, args)
    elif args.cmd == "check":
        cmd_check(api, args)
    elif args.cmd == "briefing":
        cmd_briefing(api, args)
    elif args.cmd in ("collection-valo", "orders-sync"):
        import gsheets
        getattr(gsheets, "cmd_" + args.cmd.replace("-", "_"))(api, args)
        from desk import write_desk
        write_desk()
    elif args.cmd in ("orders", "prices", "spend"):
        import ops
        getattr(ops, "cmd_" + args.cmd)(api, args)


if __name__ == "__main__":
    main()
