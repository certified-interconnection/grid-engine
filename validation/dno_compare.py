"""Post hoc realism check: engine transmission headroom vs SSEN published GSP data.

SSEN (SHEPD + SEPD) is the only DNO in validation/dno/gsp.geojson
(source: github.com/rhystheblob/gb-grid-map, data/gsp.geojson). Sites are matched
by the 4-letter code in SSEN's AssetID ("S - KINT - 01") against the engine site code.
This was not pre-registered. With n this small it is a sanity check, not a test.
"""
import glob, json, re, os
from scipy.stats import spearmanr

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
gsp = json.load(open(os.path.join(ROOT, "validation/dno/gsp.geojson")))["features"]
dno = {}
for f in gsp:
    p = f["properties"]
    m = re.search(r"- (\w{4}) -", p.get("AssetID") or "")
    if m:
        dno[m.group(1)] = p

eng = {}
for fn in glob.glob(os.path.join(ROOT, "kaggle_out", "**", "gb_headroom_*_dfax0.05*.json"), recursive=True):
    h = json.load(open(fn))
    for s in h["sites"]:
        eng.setdefault(s["site"], {"queued_mw": s["queued_mw"]})[h["season"]] = s["headroom_p1_mw"]

rows = []
for code in sorted(set(eng) & set(dno)):
    e, p = eng[code], dno[code]
    seas = {k: v for k, v in e.items() if k in ("winter", "spring", "summer", "autumn")}
    conn, cont = p.get("Connected_Generation__MW_"), p.get("Contracted_Generation__MW_")
    rows.append({
        "site": code, "gsp": p["GSP_NAME"], "area": p["Map___License_Area"],
        "engine_min_season_mw": min(seas.values()), "engine_winter_mw": seas.get("winter"),
        "engine_queued_mw": e["queued_mw"],
        "dno_gen_rag": p.get("Substation_Generation_RAG_Status"),
        "dno_gen_constraint": p.get("Generation_Constraint"),
        "dno_connected_mw": conn, "dno_contracted_mw": cont,
        "dno_contracted_over_connected": round(cont / conn, 2) if conn and cont else None,
        "dno_est_headroom_mw": p.get("Estimated_Generation_Headroom__MW_"),
    })

import collections
rag = dict(collections.Counter(p.get("Substation_Generation_RAG_Status") for p in dno.values()))
out = {"ssen_gen_rag_all_gsps": rag, "n_matched": len(rows), "engine_sites": len(eng), "ssen_gsps": len(dno), "rows": rows}
r = [x for x in rows if x["dno_contracted_over_connected"]]
if len(r) >= 4:
    rho, p = spearmanr([x["engine_min_season_mw"] for x in r], [x["dno_contracted_over_connected"] for x in r])
    out["spearman_engine_vs_dno_oversubscription"] = {"n": len(r), "rho": round(float(rho), 3), "p_two_sided": round(float(p), 3),
        "expect": "negative (less engine headroom where DNO is more oversubscribed)"}
os.makedirs(os.path.join(ROOT, "results"), exist_ok=True)
json.dump(out, open(os.path.join(ROOT, "results/gb_dno_compare.json"), "w"), indent=1)
for x in rows:
    print(x["site"], x["gsp"], x["area"], "| engine min", x["engine_min_season_mw"], "winter", x["engine_winter_mw"],
          "| DNO RAG", x["dno_gen_rag"], x["dno_gen_constraint"], "conn", x["dno_connected_mw"], "contr", x["dno_contracted_mw"],
          "ratio", x["dno_contracted_over_connected"], "hr", x["dno_est_headroom_mw"])
print(out.get("spearman_engine_vs_dno_oversubscription"))
