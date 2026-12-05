"""Fusionne un JSON d'achats (extraits des mails par la passe IA) dans data/spend.csv, sans doublon,
associe un release Discogs (collection) quand c'est sans ambiguite, et recupere le plus bas Discogs."""
import csv, json, re, sys, unicodedata
from datetime import datetime
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from vinyl import load_env, Discogs, load_json, save_json, clean_artist
import ops

COLS = ops.SPEND_COLS


def norm(s):
    s = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def main(src):
    new = json.loads(Path(src).read_text(encoding="utf-8-sig"))
    rows = ops._read_spend()
    key = lambda r: (r.get("date"), r.get("source"), r.get("order_ref"), norm(r.get("title")))
    have = {key(r) for r in rows}
    col = load_json("collection.json") or []
    idx = []
    for it in col:
        bi = it.get("basic_information") or {}
        for a in bi.get("artists") or []:
            idx.append((norm(clean_artist(a.get("name"))), norm(bi.get("title")), bi.get("id")))
    added = 0
    for r in new:
        if key(r) in have:
            continue
        if not r.get("release_id") and "/" not in r.get("artist", "") and "lot" not in norm(r.get("title")) and r.get("artist") not in ("?", "Divers"):
            a, t = norm(r["artist"]), norm(r["title"])
            hits = {rid for ia, it_, rid in idx if ia == a and it_ and (t.startswith(it_) or it_.startswith(t.split(" ")[0] if t else "#"))}
            hits = {rid for ia, it_, rid in idx if ia == a and it_ and it_ in t} or hits
            if len(hits) == 1:
                r["release_id"] = str(hits.pop())
        rows.append({c: r.get(c, "") for c in COLS})
        have.add(key(r))
        added += 1
    rows.sort(key=lambda r: r.get("date", ""), reverse=True)
    with ops.SPEND.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=COLS)
        w.writeheader()
        w.writerows(rows)
    # plus bas Discogs pour les releases identifies
    cache = load_json("prices.json", {}) or {}
    today = datetime.now().strftime("%Y-%m-%d")
    api = Discogs(load_env())
    for r in rows:
        rid = str(r.get("release_id") or "")
        if rid.isdigit() and cache.get(rid, {}).get("date") != today:
            st = api.get(f"https://api.discogs.com/marketplace/stats/{rid}?curr_abbr=EUR") or {}
            try:
                sug = api.get(f"https://api.discogs.com/marketplace/price_suggestions/{rid}") or {}
            except Exception:
                sug = {}
            nm = (sug.get("Near Mint (NM or M-)") or {}).get("value")
            cache[rid] = {**cache.get(rid, {}), "date": today, "kind": cache.get(rid, {}).get("kind", "spend"),
                          "artist": r["artist"], "title": r["title"],
                          "lowest": (st.get("lowest_price") or {}).get("value"), "num_for_sale": st.get("num_for_sale"),
                          "sugg_nm": round(nm, 2) if nm else None}
    save_json("prices.json", cache)
    print(f"spend.csv: {added} ajoutes, {len(rows)} lignes, {sum(1 for r in rows if r.get('release_id'))} avec release Discogs")


if __name__ == "__main__":
    main(sys.argv[1])
