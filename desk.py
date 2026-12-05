"""Daily collector desk — light UI, logistics + drops, not a museum."""
from __future__ import annotations

import json
from pathlib import Path

from vinyl import ROOT, collection_items, clean_artist, load_json

OUT = ROOT / "data" / "desk.html"


def _owned_names() -> set[str]:
    names = set()
    try:
        col = collection_items()
    except SystemExit:
        return names
    for item in col:
        bi = item.get("basic_information") or {}
        for a in bi.get("artists") or []:
            names.add(clean_artist(a.get("name", "")).casefold())
    return names


def payload() -> dict:
    today = load_json("today.json") or {}
    owned = _owned_names()
    hits = []
    for h in today.get("hits") or []:
        art = (h.get("artist") or "")
        hits.append({**h, "owned": art.casefold() in owned})
    return {
        "date": today.get("date") or "",
        "logistics": today.get("logistics") or [],
        "hits": hits,
        "reddit": today.get("reddit") or [],
        "ebay": today.get("ebay") or [],
        "apple": today.get("apple_music") or {},
        "ops": ops_section(),
        "valo": load_json("collection_valo.json", {}) or {},
        "spend2": __import__("ops").spend_summary(load_json("prices.json", {}) or {}),
        "suivi": load_json("orders_sync.json", {}) or {},
    }


def ops_section() -> dict:
    import ops
    prices = load_json("prices.json", {}) or {}
    orders = (load_json("orders.json", {}) or {}).get("orders", [])
    return {"orders": orders[:15], "inv": ops.inventory_flags(prices), "wants": ops.want_rows(prices),
            "spend": ops.spend_rows(prices)}


TEMPLATE = r"""<!DOCTYPE html>
<html lang="fr">
<head>
<meta charset="utf-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1"/>
<title>Aujourd’hui · VinylOps</title>
<link rel="preconnect" href="https://fonts.googleapis.com"/>
<link href="https://fonts.googleapis.com/css2?family=Outfit:wght@420;550;700&display=swap" rel="stylesheet"/>
<style>
:root {
  --bg:#f3efe6; --card:#fffcf7; --ink:#1c1914; --dim:#6b6458;
  --line:#e6dfd2; --go:#1f7a4c; --hunt:#2f4fd1; --watch:#b86a00; --miss:#c23b2e;
}
* { box-sizing:border-box; margin:0 }
body { background:var(--bg); color:var(--ink); font:16px/1.45 Outfit,system-ui,sans-serif; padding:28px 20px 80px; }
a { color:inherit }
.wrap { max-width:820px; margin:0 auto }
.kicker { font-size:12px; letter-spacing:.16em; text-transform:uppercase; color:var(--dim); font-weight:550 }
h1 { font-size:34px; letter-spacing:-.04em; margin:4px 0 28px; font-weight:700 }
h2 { font-size:12px; letter-spacing:.14em; text-transform:uppercase; color:var(--dim); margin:28px 0 10px; font-weight:550 }
.card {
  background:var(--card); border:1px solid var(--line); border-radius:18px;
  padding:14px 16px; margin:0 0 10px; display:grid; grid-template-columns:auto 1fr auto;
  gap:12px; align-items:center; text-decoration:none;
}
.card:hover { border-color:#cfc6b6 }
.ico {
  width:36px; height:36px; border-radius:10px; display:grid; place-items:center;
  font-size:11px; font-weight:700; letter-spacing:.04em; color:#fff;
}
.ico.fnac { background:#eab011; color:#1c1914 }
.ico.reddit { background:#ff4500 }
.ico.ebay { background:#0064d2 }
.ico.apple { background:#111 }
.t { font-weight:700; font-size:15px }
.s { color:var(--dim); font-size:13px; margin-top:2px }
.pill {
  font-size:11px; font-weight:700; padding:5px 9px; border-radius:99px; white-space:nowrap;
}
.pill.go { background:#d8f3e4; color:var(--go) }
.pill.hunt { background:#e4e8ff; color:var(--hunt) }
.pill.watch { background:#ffe9c2; color:var(--watch) }
.pill.miss { background:#ffd9d4; color:var(--miss) }
.pill.mute { background:#eeeae2; color:var(--dim) }
.note {
  background:#fff; border:1px dashed var(--line); border-radius:16px; padding:16px; color:var(--dim); font-size:14px;
}
.row { display:flex; flex-wrap:wrap; gap:8px }
.chip { background:#fff; border:1px solid var(--line); border-radius:99px; padding:8px 12px; font-size:13px; font-weight:550; text-decoration:none }
</style>
</head>
<body>
<div class="wrap">
  <p style="margin:0 0 14px"><a class="chip" href="notifications.html">🔔 Notifications</a></p>
  <div class="kicker" id="day"></div>
  <h1>À faire. Pas à regarder.</h1>

  <h2>Logistique — tes mails</h2>
  <div id="log"></div>

  <h2>Tes artistes — Reddit / FNAC / D2C</h2>
  <div id="hits"></div>

  <h2>eBay — recherches prêtes</h2>
  <div class="row" id="ebay"></div>

  <h2>Reddit — le reste du flux</h2>
  <div id="reddit"></div>

  <h2>Dépenses et achats</h2>
  <div id="spend2"></div>

  <h2>Collection — valorisation</h2>
  <div id="valo"></div>
  <h2>Commandes — suivi des achats</h2>
  <div id="suivi"></div>

  <h2>Commandes vendeur Discogs</h2>
  <div id="orders"></div>
  <h2>Tes annonces vs plus bas</h2>
  <div id="inv"></div>
  <h2>Wantlist — plus bas en vente</h2>
  <div id="wants"></div>
  <h2>Dépenses (data/spend.csv)</h2>
  <div id="spend"></div>
  <p class="note">Référence = prix suggéré Discogs (NM) si dispo, sinon plus bas en vente. Ce n'est pas la médiane des ventes (absente de l'API).</p>

  <h2>Apple Music</h2>
  <p class="note" id="apple"></p>
</div>
<script>
const D = /*DATA*/null;
const $ = s => document.querySelector(s);
$("#day").textContent = D.date;
const src = s => `<div class="ico ${s}">${(s||"").slice(0,2).toUpperCase()}</div>`;
function cards(list, extra) {
  return list.map(x => {
    const href = x.url ? `href="${x.url}"` : "";
    const tag = x.url ? "a" : "div";
    return `<${tag} class="card" ${href}>${src(x.src)}<div><div class="t">${x.title}</div><div class="s">${extra(x)}</div></div><span class="pill ${x.tone||"mute"}">${x.owned?"déjà en coll.":(x.tone==="miss"?"urgent":x.tone==="go"?"ok":x.src)}</span></${tag}>`;
  }).join("");
}
$("#log").innerHTML = cards(D.logistics, x => x.detail||"");
$("#hits").innerHTML = cards(D.hits, x => (x.artist? x.artist+" · ":"")+(x.why||""));
$("#ebay").innerHTML = (D.ebay||[]).map(e => `<a class="chip" href="${e.url}">${e.q}</a>`).join("");
$("#reddit").innerHTML = (D.reddit||[]).map(r => `<a class="card" href="${r.url}"><div class="ico reddit">R</div><div><div class="t">${r.title}</div></div><span class="pill mute">flux</span></a>`).join("");
const O = D.ops||{};
const row = (t,s,pill,tone) => `<div class="card"><div class="ico apple">DG</div><div><div class="t">${t}</div><div class="s">${s}</div></div><span class="pill ${tone}">${pill}</span></div>`;
$("#orders").innerHTML = (O.orders||[]).map(o => row(`#${o.id} · ${o.buyer||""}`, `${o.status} · ${o.total} ${o.currency||""} (port ${o.shipping}) · activité ${(o.last_activity||"").slice(0,16)}`, o.flags.length? o.flags.join(" ; ") : "ok", o.flags.length?"miss":"go")).join("") || '<p class="note">Aucune commande.</p>';
$("#inv").innerHTML = (O.inv||[]).sort((a,b)=>b.flags.length-a.flags.length).map(i => row(`${i.artist} — ${i.title}`, `${i.status} · demandé ${i.ask} € · plus bas ${i.lowest??"?"} € · ${i.num_for_sale??"?"} en vente`, i.flags.length? i.flags.join(" ; ") : "ok", i.flags.length?"watch":"mute")).join("") || '<p class="note">Pas d\'annonces.</p>';
$("#wants").innerHTML = (O.wants||[]).map(w => row(`${w.artist} — ${w.title}`, `plus bas ${w.lowest??"aucun"} € · ${w.num_for_sale??0} en vente`, w.num_for_sale? "dispo":"rien", w.num_for_sale?"hunt":"mute")).join("");
$("#spend").innerHTML = (O.spend||[]).map(r => row(`${r.artist} — ${r.title}`, `${r.date} · ${r.source} · ${r.price_eur} € vs réf ${r.ref??"?"}`, r.label, r.label==="FOMO"?"miss":r.label==="bonne affaire"?"go":"mute")).join("") || '<p class="note">Ledger vide — ajoute tes achats dans data/spend.csv.</p>';
const S2 = D.spend2||{}, T = S2.totaux||{};
const eur = v => (Math.round(v*100)/100).toLocaleString("fr-FR",{minimumFractionDigits:2})+" €";
const tot = k => { const t=T[k]||{total:0,n:0,par_boutique:[]}; return `<div class="card" style="display:block"><div class="t">${k==="mois"?"Ce mois-ci":k==="30j"?"30 derniers jours":"90 derniers jours"} : ${eur(t.total)} <span class="s">(${t.n} achats)</span></div><div class="s">${t.par_boutique.map(([b,v])=>b+" "+eur(v)).join(" · ")}</div></div>`; };
const tone = l => l==="FOMO"?"miss":l==="bonne affaire"?"go":l==="prix marche"?"mute":"mute";
const stTone = s => s==="retard"?"miss":s==="précommande"?"hunt":s==="livré"?"go":"watch";
const srow = r => `<${r.url?'a':'div'} class="card" ${r.url?`href="${r.url}" target="_blank"`:""}><div class="ico apple">€</div><div><div class="t">${r.artist} — ${r.title}</div><div class="s">${r.date} · ${r.source}${r.order_ref?" · #"+r.order_ref:""} · ${r.price_eur!==""?eur(+r.price_eur):"?"}${r.shipping_eur?" + "+eur(+r.shipping_eur)+" port/taxes":""}${r.ref?" · plus bas Discogs "+eur(r.ref):""}${r.release_date?" · sortie "+r.release_date:""}${r.note?" · "+r.note:""}</div></div><span class="pill ${stTone(r.status)}">${r.status||"?"}</span>${r.ref?`<span class="pill ${tone(r.label)}">${r.label}</span>`:""}</${r.url?'a':'div'}>`;
$("#spend2").innerHTML = (S2.rows&&S2.rows.length) ? (tot("mois")+tot("30j")+tot("90j")
  + ((S2.retards||[]).length? `<h2>En retard</h2>`+S2.retards.map(srow).join(""):"")
  + `<h2>Précommandes en attente</h2>` + (S2.precommandes||[]).map(srow).join("")
  + `<h2>Tous les achats (90 j)</h2>` + S2.rows.map(srow).join("") + `<p class="note">${S2.note}</p>`)
  : '<p class="note">Aucun achat dans data/spend.csv.</p>';
const V = D.valo||{}, SU = D.suivi||{};
$("#valo").innerHTML = V.total ? row(`Valeur totale : ${Math.round(V.total).toLocaleString("fr-FR")} €`, `${V.updated}/${V.releases} disques valorisés · dernière synchro ${V.date}${V.dry_run?" (test, non écrit)":""} · ${V.note}`, "collection", "go")
  + (V.top_up||[]).slice(0,5).map(m => row(`▲ ${m.artist} — ${m.title}`, `${m.old} € → ${m.new} € (${m.ref_kind})`, `+${m.delta} €`, "go")).join("")
  + (V.top_down||[]).slice(0,5).map(m => row(`▼ ${m.artist} — ${m.title}`, `${m.old} € → ${m.new} € (${m.ref_kind})`, `${m.delta} €`, "miss")).join("")
  : '<p class="note">Pas encore de valorisation (commande collection-valo, dimanche 07:00).</p>';
const it = (x,t) => row(x.article, `${x.date} · ${x.plateforme} · ${x.prix??"?"} € · ${x.tracking||"sans tracking"} · ${x.age} j`, x.ctrl, t);
$("#suivi").innerHTML = SU.date ? `<p class="note">Synchro ${SU.date}${SU.dry_run?" (test, non écrit)":""} · ${(SU.open||[]).length} en cours · ${(SU.late||[]).length} en retard / à vérifier · ${(SU.delivered||[]).length} livrées (30 j) · ${SU.unknown_old} anciennes au statut inconnu</p>`
  + (SU.late||[]).slice(0,12).map(x => it(x,"miss")).join("") + (SU.open||[]).slice(0,12).map(x => it(x,"hunt")).join("") + (SU.delivered||[]).slice(0,6).map(x => it(x,"go")).join("")
  : '<p class="note">Pas encore de synchro (commande orders-sync, chaque jour 07:45).</p>';
$("#apple").textContent = (D.apple&&D.apple.need) || "—";
</script>
</body>
</html>
"""


def render(data: dict) -> str:
    blob = json.dumps(data, ensure_ascii=False)
    return TEMPLATE.replace("/*DATA*/null", blob)


def write_desk() -> Path:
    html = render(payload())
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(html, encoding="utf-8")
    return OUT
