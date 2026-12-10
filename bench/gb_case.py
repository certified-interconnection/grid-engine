"""Build an open power-flow case of Great Britain's real transmission network from public NESO data.

Inputs (data/gb/, all published by NESO under the NESO Open Data Licence; see data/gb/README.md):
  etys2025_appendix_b.xlsx           ETYS 2025 Appendix B: every 2025/26 transmission circuit and transformer with
                                     R, X, B (% on 100 MVA) and seasonal thermal ratings, plus the substation index
  tec_register_2026-12-07.csv        TEC register: transmission-connected generation and the contracted queue
  fes2024_gsp_demand_2025.csv        FES 2024 regional breakdown: peak demand per grid supply point (GSP), 2025
What is approximate, and stated in the output:
  - generator dispatch: built TEC capacity at each site, dispatched by a fixed availability factor per plant type
    (DISPATCH below) and scaled together to meet demand plus 2% losses; NESO's own studies use their own backgrounds
  - demand: FES peak demand per GSP placed at that site's node of the GSP's voltage (or its lowest-voltage node)
  - not modelled in this version: HVDC links (intra-GB and interconnectors), reactive compensation, 33 kV tertiaries
    that only hang off transformers; only the largest connected AC island is kept (the report lists what was dropped)
Output: data/gb/gb_<season>.m (MATPOWER format, readable by gridengine.utility_io.load_network) and
results/gb_case_<season>.json (counts, matched shares, dropped items, dispatch totals).

    python bench/gb_case.py [--season=winter|summer]
"""
from __future__ import annotations

import csv
import json
import os
import re
import sys
from collections import defaultdict

import numpy as np

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
DATA = os.path.join(ROOT, "data", "gb")
SEASON = next((a.split("=", 1)[1] for a in sys.argv[1:] if a.startswith("--season=")), "winter")
RATE_COL = {"winter": 0, "spring": 1, "summer": 2, "autumn": 3}[SEASON]
# offshore (OFTO) radial networks are left out by default: their shunt reactors are not in Appendix B, so their cable
# charging drives offshore voltages far above 1.1 pu; each offshore farm is then an injection at its onshore TEC site
OFFSHORE = "--offshore=1" in sys.argv[1:]
# share of mechanically switched capacitor MVAr in service: with all of it in, 15 buses sit above 1.05 pu and some
# above the 1.1 pu band; with half, the case sits inside the band. A stated assumption, not NESO switching data
CAP_IN_SERVICE = 0.5
DEMAND_SCALE = {"winter": 1.0, "summer": 0.65}.get(SEASON, 0.8)   # summer peak vs winter peak, stated approximation
KV = {"4": 400.0, "2": 275.0, "1": 132.0, "6": 66.0, "3": 33.0, "5": 11.0, "7": 22.0, "8": 13.0, "9": 6.6}
# availability at winter peak by plant type keyword (first match wins); 0 = not dispatched in this background
DISPATCH = [("nuclear", 0.85), ("ccgt", 0.75), ("ocgt", 0.3), ("gas", 0.6), ("coal", 0.0), ("biomass", 0.8),
            ("pump", 0.3), ("hydro", 0.4), ("wind offshore", 0.35), ("wind onshore", 0.3), ("wind", 0.3),
            ("energy storage", 0.0), ("pv", 0.0), ("demand", 0.0), ("reactive", 0.0), ("thermal", 0.6),
            ("chp", 0.6), ("tidal", 0.2), ("waste", 0.7), ("interconnector", 0.5)]
# only these are raised toward full output when the availability-weighted dispatch is short of demand
FLEX = ("ccgt", "ocgt", "gas", "pump", "hydro", "interconnector", "chp", "thermal", "waste")


def availability(plant):
    p = (plant or "").lower()
    for k, f in DISPATCH:
        if k in p:
            return f
    return 0.5


def norm(s):
    s = re.sub(r"\(.*?\)", " ", str(s).upper())
    s = re.sub(r"\b\d+(\.\d+)?\s*/?\s*\d*\s*KV\b", " ", s)
    s = re.sub(r"\b(SUBSTATION|SUB STATION|GSP|GRID SUPPLY POINT|SWITCHING STATION|POWER STATION|\d+KV)\b", " ", s)
    return re.sub(r"[^A-Z]", "", s)


def rows(ws, start):
    for r in ws.iter_rows(min_row=start, values_only=True):
        if r and any(c is not None for c in r):
            yield r


def num(x, default=0.0):
    try:
        return float(x)
    except (TypeError, ValueError):
        return default


def main():
    import openpyxl
    wb = openpyxl.load_workbook(os.path.join(DATA, "etys2025_appendix_b.xlsx"), read_only=True, data_only=True)
    sites = {}                                        # site code -> name
    for s in ("B-1-1a", "B-1-1b", "B-1-1c", "B-1-1d"):
        for r in rows(wb[s], 3):
            if r[0] and r[1]:
                sites.setdefault(str(r[0]).strip().upper(), str(r[1]).strip())
    br = []                                           # (n1, n2, r, x, b, rating, kind)
    for s in ("B-2-1a", "B-2-1b", "B-2-1c"):
        for r in rows(wb[s], 3):
            if r[0] and r[1] and r[6] is not None:
                br.append((str(r[0]).strip(), str(r[1]).strip(), num(r[5]) / 100, num(r[6]) / 100, num(r[7]) / 100,
                           num(r[8 + RATE_COL]), "circuit"))
    for r in (rows(wb["B-2-1d"], 3) if OFFSHORE else []):
        if r[2] and r[3] and r[8] is not None:
            br.append((str(r[2]).strip(), str(r[3]).strip(), num(r[7]) / 100, num(r[8]) / 100, num(r[9]) / 100,
                       num(r[10]), "offshore circuit"))
    for s in ("B-3-1a", "B-3-1b", "B-3-1c"):
        for r in rows(wb[s], 3):
            if r[0] and r[1] and r[3] is not None:
                br.append((str(r[0]).strip(), str(r[1]).strip(), num(r[2]) / 100, num(r[3]) / 100, num(r[4]) / 100,
                           num(r[5]), "transformer"))
    for r in (rows(wb["B-3-1d"], 3) if OFFSHORE else []):
        if r[2] and r[3] and r[5] is not None:
            br.append((str(r[2]).strip(), str(r[3]).strip(), num(r[4]) / 100, num(r[5]) / 100, num(r[6]) / 100,
                       num(r[7]), "offshore transformer"))
    n_raw = len(br)
    # zero-impedance entries are bus couplers; keep them as a tiny reactance (1e-4 pu) so busbar sections stay joined
    n_zero_x = sum(1 for b in br if abs(b[3]) <= 1e-6)
    br = [(b[0], b[1], b[2], max(abs(b[3]), 1e-4), b[4], b[5], b[6]) for b in br if b[0] != b[1]]

    # largest connected AC island
    nodes = sorted({b[0] for b in br} | {b[1] for b in br})
    idx = {n: i for i, n in enumerate(nodes)}
    parent = list(range(len(nodes)))
    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]; a = parent[a]
        return a
    for b in br:
        parent[find(idx[b[0]])] = find(idx[b[1]])
    comp = defaultdict(list)
    for n in nodes:
        comp[find(idx[n])].append(n)
    main_nodes = set(max(comp.values(), key=len))
    dropped_nodes = len(nodes) - len(main_nodes)
    br = [b for b in br if b[0] in main_nodes]
    nodes = sorted(main_nodes)
    kv = {n: KV.get(n[4] if len(n) > 4 else "", 132.0) for n in nodes}
    by_site = defaultdict(list)
    for n in nodes:
        by_site[n[:4].upper()].append(n)

    # site matching for TEC connection sites
    name_to_code = {}
    for code, name in sites.items():
        name_to_code.setdefault(norm(name), code)
    def site_of(conn):
        base = re.split(r"\s+\d{2,3}(\.\d)?\s*/?\s*\d*\s*kV", str(conn), flags=re.I)[0]
        k = norm(base)
        if k in name_to_code and name_to_code[k] in by_site:
            return name_to_code[k]
        cands = [c for nk, c in name_to_code.items() if k and len(k) >= 5 and (nk.startswith(k) or k.startswith(nk))
                 and c in by_site]
        return cands[0] if len(cands) == 1 else None

    gens, unmatched_gen_mw, matched_gen_mw = defaultdict(lambda: defaultdict(float)), 0.0, 0.0
    queue = []
    with open(os.path.join(DATA, "tec_register_2026-12-07.csv"), encoding="utf-8-sig", errors="replace") as f:
        for r in csv.DictReader(f):
            code = site_of(r.get("Connection Site", ""))
            mw_conn = num(r.get("MW Connected"))
            if mw_conn > 0:
                if code:
                    gens[code][r.get("Plant Type", "")] += mw_conn; matched_gen_mw += mw_conn
                else:
                    unmatched_gen_mw += mw_conn
            if r.get("Project Status") != "Built" and num(r.get("MW Increase / Decrease")) > 0:
                m = re.search(r"(20\d\d)", r.get("MW Effective From") or "")
                queue.append(dict(project=r.get("Project ID"), site=code, connection_site=r.get("Connection Site"),
                                  mw=num(r.get("MW Increase / Decrease")), year=int(m.group(1)) if m else None,
                                  status=r.get("Project Status"), plant=r.get("Plant Type")))

    # built interconnectors (HVDC to Europe and Ireland), as import capacity at their onshore site
    ic_unmatched = 0.0
    with open(os.path.join(DATA, "interconnector_register_2026-12-07.csv"), encoding="utf-8-sig", errors="replace") as f:
        for r in csv.DictReader(f):
            mw = num(r.get("MW Import - Current"))
            if r.get("Project Status") == "Built" and mw > 0:
                code = site_of(r.get("Connection Site", ""))
                if code:
                    gens[code]["Interconnector import"] += mw
                else:
                    ic_unmatched += mw

    # demand per GSP
    dem, unmatched_dem = defaultdict(float), 0.0
    with open(os.path.join(DATA, "fes2024_gsp_demand_2025.csv"), encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            if r["scenario"] != "HT" or r["type"] == "Z":
                continue
            dem[r["GSP"]] += num(r["DemandPk"]) * DEMAND_SCALE
    load_at = defaultdict(float)
    for g, mw in dem.items():
        code = g[:4].upper()
        cand = by_site.get(code)
        if not cand:
            unmatched_dem += mw; continue
        m = re.match(r"^[A-Z]{4}_?(\d)", g.upper())
        digit = m.group(1) if m else None
        grid = [n for n in cand if kv[n] >= 132] or cand          # GSPs are at 132 kV and up, never a 33 kV tertiary
        pick = [n for n in grid if digit and n[4] == digit]
        if not pick:
            lo = min(kv[n] for n in grid); pick = [n for n in grid if kv[n] == lo]
        for n in pick:                                     # a GSP feeds every busbar section at that voltage
            load_at[n] += mw / len(pick)
    total_load = sum(load_at.values())

    # dispatch
    units = []
    for code, plants in gens.items():
        hi = max(kv[n] for n in by_site[code]); top = [n for n in by_site[code] if kv[n] == hi]
        for plant, mw in plants.items():
            for node in top:                              # spread over the busbar sections at the connection voltage
                units.append([node, plant, mw / len(top), availability(plant) * mw / len(top)])
    # meet demand + 2% losses: scale the availability-weighted dispatch; if that isn't enough, raise every unit with a
    # nonzero availability toward its full capacity in proportion (water-filling), so no single slack unit carries it
    need = 1.02 * total_load
    avail = sum(u[3] for u in units)
    if avail >= need:
        scale = need / avail
        for u in units:
            u[3] *= scale
    else:
        scale = 1.0
        for _ in range(50):
            gap = need - sum(u[3] for u in units)
            room = [(u, u[2] - u[3]) for u in units if any(k in (u[1] or "").lower() for k in FLEX) and u[2] - u[3] > 1e-6]
            tot = sum(r for _, r in room)
            if gap <= 1e-3 or tot <= 0:
                break
            for u, r in room:
                u[3] += min(r, gap * r / tot)
    shortfall = max(0.0, need - sum(u[3] for u in units))

    # mechanically switched capacitors (in service at winter peak), as fixed shunts; reactors and SVCs left out
    shunt = defaultdict(float)
    for sh in ("B-4-1a", "B-4-1b", "B-4-1c"):
        for r in rows(wb[sh], 3):
            if r[1] and r[5] is not None and "capacitor" in str(r[5]).lower():
                n = str(r[1]).strip()
                if n in main_nodes:
                    shunt[n] += CAP_IN_SERVICE * num(r[3])

    # MATPOWER arrays (bus numbers 1..n in node order)
    num_of = {n: i + 1 for i, n in enumerate(nodes)}
    gen_nodes = {u[0] for u in units if u[3] > 0}
    slack = max(units, key=lambda u: u[3])[0]
    bus = []
    for n in nodes:
        t = 3 if n == slack else (2 if n in gen_nodes else 1)
        p = load_at.get(n, 0.0); q = p * 0.2
        bus.append([num_of[n], t, p, q, 0, shunt.get(n, 0.0), 1, 1.0, 0, kv[n], 1, 1.1, 0.9])
    gen = []
    for node, plant, mw, av in units:
        if av <= 0:
            continue
        pg = av
        gen.append([num_of[node], pg, 0, 9999, -9999, 1.0, 100, 1, mw, 0])
    branch = []
    for n1, n2, r, x, b, rate, kind in br:
        tap = 1.0 if "transformer" in kind else 0.0
        branch.append([num_of[n1], num_of[n2], r, x, b, rate if rate > 0 else 0, 0, 0, tap, 0, 1, -360, 360])

    os.makedirs(os.path.join(ROOT, "results"), exist_ok=True)
    out_m = os.path.join(DATA, f"gb_{SEASON}.m")
    with open(out_m, "w") as f:
        f.write(f"function mpc = gb_{SEASON}\n% Open approximation of GB's transmission network from NESO public data "
                f"(ETYS 2025 Appendix B, TEC register, FES 2024). See bench/gb_case.py.\nmpc.version = '2';\nmpc.baseMVA = 100;\n")
        for name, arr in (("bus", bus), ("gen", gen), ("branch", branch)):
            f.write(f"mpc.{name} = [\n")
            for row in arr:
                f.write("\t" + "\t".join(f"{v:.6g}" for v in row) + ";\n")
            f.write("];\n")
        f.write("mpc.bus_name = {\n" + "".join(f"\t'{n}';\n" for n in nodes) + "};\n")
    rep = dict(season=SEASON, rating_column=["winter", "spring", "summer", "autumn"][RATE_COL],
               buses=len(nodes), branches=len(branch), zero_impedance_couplers_kept_at_1e4_inverse=n_zero_x,
               dropped_nodes_outside_main_island=dropped_nodes,
               branches_without_rating=int(sum(1 for b in branch if b[5] == 0)),
               load_mw=round(total_load, 1), demand_scale=DEMAND_SCALE, demand_unmatched_mw=round(unmatched_dem, 1),
               gen_built_mw_matched=round(matched_gen_mw, 1), gen_built_mw_unmatched=round(unmatched_gen_mw, 1),
               dispatch_available_mw=round(avail, 1), dispatch_scale=round(scale, 4),
               dispatch_shortfall_mw_to_slack=round(shortfall, 1), slack_node=slack, generators=len(gen), interconnector_import_unmatched_mw=round(ic_unmatched, 1),
               capacitor_mvar=round(sum(shunt.values()), 1),
               queue_projects=len(queue), queue_mw=round(sum(q["mw"] for q in queue), 1),
               queue_mw_matched_to_existing_site=round(sum(q["mw"] for q in queue if q["site"]), 1),
               not_modelled=["intra-GB HVDC links", "reactors and SVCs (capacitors are in)", "generator Q limits"] + ([] if OFFSHORE else ["offshore radial networks (farms injected at their onshore TEC site)"]))
    json.dump(dict(report=rep, queue=queue, node_names=nodes), open(os.path.join(ROOT, "results", f"gb_case_{SEASON}.json"), "w"), indent=1)
    print(json.dumps(rep, indent=1))


if __name__ == "__main__":
    main()
