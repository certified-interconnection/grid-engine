"""PJM public per-project interconnection study reports: index, sample, download, extract.

1. Index every study document URL that PJM's own PlanningQueues.xml lists (feasibility, system
   impact, facilities), plus Transition Cycle 2 Phase reports probed at PJM's TC2 URL pattern.
   -> data/pjm_reports/index.csv
2. Download a stratified sample (eras x document types x fuels) politely: one request every
   DELAY seconds, robots.txt checked (www.pjm.com disallows only /xsl/, /temp/, /sitecore and
   similar admin paths). Raw files go to data/pjm_reports/raw/ (not committed).
3. Extract with plain pattern rules (heuristic, see RESULT_PJM_REPORTS.md for what they miss):
   study date, contingency categories cited, overloaded facility records (thermal) and voltage
   violation statements, network upgrade IDs and upgrade classes, total cost.
   -> results/pjm_reports.json, data/pjm_reports/extract.csv

    python bench/pjm_reports.py            # about 4 minutes, almost all of it the polite delay
"""
from __future__ import annotations

import csv
import hashlib
import html
import json
import os
import re
import subprocess
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from collections import Counter

import numpy as np

XML = r"C:/Users/sehaj/certinter/pjm-queue-data/data/raw/PlanningQueues.xml"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DIR = os.path.join(ROOT, "data", "pjm_reports")
RAW = os.path.join(DIR, "raw")
OUT = os.path.join(ROOT, "results", "pjm_reports.json")
DELAY = 2.5
UA = "Mozilla/5.0 (compatible; grid-engine research script; low rate)"
SEED = 7
DOC_FIELDS = {"FeasibilityStudy": "feasibility", "SystemImpactStudy": "system_impact",
              "FacilitiesStudy": "facilities"}
ERAS = [("pre-2008", r"^[O-T]$"), ("2008-2012", r"^[U-Y]$"), ("2013-2017", r"^(Z|AA|AB|AC|AD)$"),
        ("2018-2021", r"^(AE|AF|AG|AH)$")]
PER_CELL = 4
TC2_PROBES = 10


def letter(pn):
    m = re.match(r"^([A-Z]+)", pn or "")
    return m.group(1) if m else ""


def era_of(L):
    for name, pat in ERAS:
        if re.match(pat, L):
            return name
    return None


def fuel_group(f):
    f = (f or "").lower()
    for k in ("solar", "wind", "storage", "natural gas", "nuclear", "coal"):
        if k in f:
            return "solar+storage" if (k == "solar" and "storage" in f) else k
    return "other"


def build_index():
    root = ET.parse(XML).getroot()
    rows = []
    for e in root:
        pn = (e.findtext("ProjectNumber") or "").strip()
        base = dict(project=pn, letter=letter(pn), fuel=(e.findtext("Fuel") or "").strip(),
                    to=(e.findtext("TransmissionOwner") or "").strip(),
                    state=(e.findtext("State") or "").strip(),
                    mw=(e.findtext("MaximumFacilityOutput") or "").strip(),
                    status=(e.findtext("Status") or "").strip(),
                    submitted=(e.findtext("SubmittedDate") or "").strip(),
                    project_type=(e.findtext("ProjectType") or "").strip())
        for fld, kind in DOC_FIELDS.items():
            u = (e.findtext(fld) or "").strip()
            if u.startswith("http"):
                rows.append(dict(base, doc_type=kind, url=u, source="PlanningQueues.xml"))
    return rows


def fetch(url, path):
    # PJM 308-redirects /pub/ to /pjmfiles/pub/; urllib follows 308 on recent Pythons, rewrite anyway
    url2 = url.replace("www.pjm.com/pub/", "www.pjm.com/pjmfiles/pub/")
    req = urllib.request.Request(url2, headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            data = r.read()
            code = r.status
            ctype = r.headers.get("Content-Type", "")
    except urllib.error.HTTPError as ex:
        return dict(http=ex.code, bytes=0, content_type="", sha256="")
    except Exception as ex:  # noqa: BLE001
        return dict(http=f"error: {type(ex).__name__}", bytes=0, content_type="", sha256="")
    with open(path, "wb") as f:
        f.write(data)
    return dict(http=code, bytes=len(data), content_type=ctype, sha256=hashlib.sha256(data).hexdigest())


def to_text(path):
    if path.lower().endswith(".pdf"):
        txt = path + ".txt"
        subprocess.run(["pdftotext", "-layout", path, txt], check=False, capture_output=True)
        return open(txt, encoding="utf8", errors="ignore").read() if os.path.exists(txt) else ""
    t = open(path, encoding="utf8", errors="ignore").read()
    t = re.sub(r"<script.*?</script>|<style.*?</style>", "", t, flags=re.S | re.I)
    t = html.unescape(re.sub(r"<[^>]+>", "\n", t))
    return re.sub(r"\n\s*\n+", "\n", t)


MONTHS = "January|February|March|April|May|June|July|August|September|October|November|December"
CT_RULES = [("N-1-1", r"n-1-1"), ("tower", r"tower"), ("breaker", r"break"),
            ("bus", r"\bbus\b"), ("base_case", r"base case|non-contingency|system normal"),
            ("single", r"single|n-1\b")]
UPG_RULES = [("reconductor_or_rebuild_line", r"reconductor|rebuild|re-build|sag|uprate the .*line|line uprate"),
             ("transformer", r"transformer|xfmr"),
             ("breaker_replacement", r"replace .*breaker|breaker replacement|new breaker"),
             ("reactive_device", r"capacitor|svc\b|statcom|reactor"),
             ("new_line_or_substation", r"new .*(line|substation|switching station)|construct a"),
             ("terminal_equipment", r"wave trap|switch|relay|jumper|\bct\b|riser|bus conductor|terminal")]


def classify(s, rules):
    s = s.lower()
    for name, pat in rules:
        if re.search(pat, s):
            return name
    return "other"


def extract(text):
    flat = re.sub(r"\s+", " ", text)
    head = re.sub(r"\s+", " ", "\n".join(text.splitlines()[:80]))
    years = []
    for m in re.finditer(rf"({MONTHS})\s+(\d{{1,2}},\s*)?((19|20)\d\d)", head):
        years.append(int(m.group(3)))
    for m in re.finditer(r"\b((19|20)\d\d)-\d\d-\d\d\b|\b\d{1,2}/\d{1,2}/((19|20)\d\d)\b", head):
        years.append(int(m.group(1) or m.group(3)))
    years = [y for y in years if y <= 2026]   # later dates in a header are projected in-service dates
    no_viol = len(re.findall(r"no violations identified|no (thermal )?overloads|none required", flat, re.I))
    # thermal overload records, three formats
    recs = []
    for m in re.finditer(r"loads from ([\d.]+)% to ([\d.]+)% \((AC|DC) power flow\) of its ([\w ]{2,20}?) rating"
                         r" \(([\d.]+) MVA\) for (the )?(.{0,90}?)(contingency|outage|base case)", flat, re.I):
        pre = flat[max(0, m.start() - 220):m.start()]
        fac = re.findall(r"[A-Z0-9][^.()]{0,80}?\d{2,3}(?:\.\d)? ?kV[^.()]{0,30}", pre)
        recs.append(dict(facility=(fac[-1].strip() if fac else ""), loading=float(m.group(2)),
                         acdc=m.group(3).upper(), contingency_type=classify(m.group(7) + " " + m.group(8), CT_RULES)))
    cells = "|".join(x.strip() for x in text.splitlines())
    for m in re.finditer(r"\|([^|]{3,120}kV[^|]{0,60})\|([^|]{1,120})\|(Single|Breaker|Tower|Bus|N-1-1|Base Case)\|"
                         r"(AC|DC)\|([\d.]+) %\|", cells):
        recs.append(dict(facility=m.group(1).strip(), contingency=m.group(2).strip(), loading=float(m.group(5)),
                         acdc=m.group(4), contingency_type=classify(m.group(3), CT_RULES)))
    # 2018-2021 PDF table rows: id, from bus, name, kV, area, to bus, name, kV, area, ckt, contingency,
    # type, rating, pre %, post %, AC|DC, MW
    for ln in text.splitlines():
        ln = re.sub(r"\s+", " ", ln.strip())
        m = re.search(r"\b\d{5,6} (\S+) (\d{2,3})\.?\d* \S+ \d{5,6} (\S+) (\d{2,3})\.?\d* \S+ (\S+) (\S+) "
                      r"([A-Za-z-]+) ([\d.]+) ([\d.]+) ([\d.]+) (AC|DC) ([\d.]+)", ln)
        if m and float(m.group(10)) >= 100.0:
            recs.append(dict(facility=f"{m.group(1)}-{m.group(3)} {m.group(2)} kV", contingency=m.group(6),
                             loading=float(m.group(10)), acdc=m.group(11),
                             contingency_type=classify(m.group(7), CT_RULES)))
    seen, uniq = set(), []
    for r in recs:
        k = (r["facility"].lower(), r.get("contingency", r["contingency_type"]).lower())
        if k not in seen:
            seen.add(k)
            uniq.append(r)
    facilities = {r["facility"].lower() for r in uniq if r["facility"]}
    ct = Counter(r["contingency_type"] for r in uniq)
    pcodes = Counter(re.findall(r"_P(\d)[-_#]", flat))
    mentions = {name: len(re.findall(pat, flat, re.I)) for name, pat in CT_RULES}
    volt = [s for s in re.split(r"(?<=[.;])\s", flat)
            if re.search(r"voltage (drop|magnitude|violation|deviation|collapse)|(low|high) voltage", s, re.I)
            and not re.search(r"\bno\b|not (identified|found)|none", s, re.I)
            and re.search(r"violat|below|exceed|criteria", s, re.I)]
    upg_re = re.compile(r"\b([nNbB]\d{4,5}(?:\.\d+)?)\b")
    upg_ids, upg_cls = set(), Counter()
    for m in upg_re.finditer(cells):
        uid = m.group(1).lower()
        if uid in upg_ids:
            continue
        upg_ids.add(uid)
        ctx = cells[m.end():m.end() + 250]
        upg_cls[classify(ctx, UPG_RULES)] += 1
    totals = []
    for m in re.finditer(r"total[^$|\n]{0,60}[|\s]{1,4}\$\s?([\d,]{4,}(?:\.\d+)?)", cells, re.I):
        try:
            totals.append(float(m.group(1).replace(",", "")))
        except ValueError:
            pass
    for ln in text.splitlines():
        if re.search(r"total", ln, re.I):
            for v in re.findall(r"\$\s?([\d,]{4,}(?:\.\d+)?)", ln):
                try:
                    totals.append(float(v.replace(",", "")))
                except ValueError:
                    pass
    return dict(
        study_year=max(years) if years else None, first_year=min(years) if years else None,
        n_overload_records=len(uniq), n_overloaded_facilities=len(facilities), n_no_violation_statements=no_viol,
        overload_contingency_types=dict(ct), overload_ac=sum(r["acdc"] == "AC" for r in uniq),
        overload_dc=sum(r["acdc"] == "DC" for r in uniq),
        max_loading_pct=max([r["loading"] for r in uniq], default=None),
        contingency_mentions=mentions, nerc_pcodes_in_names=dict(pcodes),
        n_voltage_violation_statements=len(volt), voltage_examples=[v[:200] for v in volt[:2]],
        n_upgrade_ids=len(upg_ids), upgrade_classes=dict(upg_cls),
        max_total_cost=max(totals) if totals else None,
        short_circuit_mentioned=bool(re.search(r"short circuit", flat, re.I)),
        stability_mentioned=bool(re.search(r"stability", flat, re.I)),
        n_chars=len(flat),
    )


def sample(index):
    rng = np.random.default_rng(SEED)
    picks = []
    for era, _ in ERAS:
        for kind in DOC_FIELDS.values():
            cell = [r for r in index if era_of(r["letter"]) == era and r["doc_type"] == kind
                    and r["project_type"] == "Generation Interconnection"]
            by_fuel = {}
            for r in cell:
                by_fuel.setdefault(fuel_group(r["fuel"]), []).append(r)
            fuels = sorted(by_fuel)
            rng.shuffle(fuels)
            got = []
            i = 0
            while len(got) < PER_CELL and any(by_fuel.values()):
                f = fuels[i % len(fuels)]
                i += 1
                if by_fuel[f]:
                    got.append(by_fuel[f].pop(int(rng.integers(len(by_fuel[f])))))
            picks += got
    return picks


def tc2_probes(index_projects):
    rng = np.random.default_rng(SEED + 1)
    cand = sorted((p for p in index_projects if re.match(r"^(AH1|AH2|AI1|AI2)-", p["project"])), key=lambda p: p["project"])
    pick = [cand[i] for i in rng.choice(len(cand), size=min(TC2_PROBES, len(cand)), replace=False)]
    rows = []
    for p in pick:
        pid = p["project"]
        url = f"https://www.pjm.com/pjmfiles/pub/planning/project-queues/TC2/PHASE_2/{pid}/{pid}_imp_PHASE_2.htm"
        rows.append(dict(p, doc_type="tc2_phase2", url=url, source="TC2 URL pattern probe"))
    return rows


def main():
    os.makedirs(RAW, exist_ok=True)
    index = build_index()
    projects = {}
    root = ET.parse(XML).getroot()
    for e in root:
        pn = (e.findtext("ProjectNumber") or "").strip()
        projects[pn] = dict(project=pn, letter=letter(pn), fuel=(e.findtext("Fuel") or "").strip(),
                            to=(e.findtext("TransmissionOwner") or "").strip(),
                            state=(e.findtext("State") or "").strip(),
                            mw=(e.findtext("MaximumFacilityOutput") or "").strip(),
                            status=(e.findtext("Status") or "").strip(),
                            submitted=(e.findtext("SubmittedDate") or "").strip(),
                            project_type=(e.findtext("ProjectType") or "").strip())
    picks = sample(index) + tc2_probes([v for v in projects.values()
                                        if v["project_type"] == "Generation Interconnection"])
    print(f"index {len(index)} URLs; sampling {len(picks)}", flush=True)
    results = []
    # REPARSE=1: reuse the files and HTTP results of the previous run, only re-extract (no requests)
    prev = {}
    if os.environ.get("REPARSE") == "1" and os.path.exists(OUT):
        prev = {x["url"]: x for x in json.load(open(OUT))["reports"]}
    for k, r in enumerate(picks):
        fn = re.sub(r"[^A-Za-z0-9_.-]", "_", r["url"].split("/")[-1])
        path = os.path.join(RAW, fn)
        if r["url"] in prev:
            meta = {c: prev[r["url"]][c] for c in ("http", "bytes", "content_type", "sha256")}
        else:
            meta = fetch(r["url"], path)
            time.sleep(DELAY)
        row = dict(r, **meta, file=fn)
        if meta["http"] == 200 and meta["bytes"] > 0:
            try:
                row["extract"] = extract(to_text(path))
            except Exception as ex:  # noqa: BLE001
                row["extract_error"] = repr(ex)
        results.append(row)
        print(f"{k + 1}/{len(picks)} {meta['http']} {r['doc_type']} {r['project']}", flush=True)
    sampled = {x["url"]: x for x in results}
    with open(os.path.join(DIR, "index.csv"), "w", newline="", encoding="utf8") as f:
        cols = ["project", "letter", "doc_type", "url", "source", "fuel", "to", "state", "mw", "status",
                "submitted", "sampled", "http", "bytes", "sha256"]
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        for r in index + [x for x in results if x["source"] != "PlanningQueues.xml"]:
            s = sampled.get(r["url"])
            w.writerow(dict(r, sampled=bool(s), http=s["http"] if s else "", bytes=s["bytes"] if s else "",
                            sha256=s["sha256"] if s else ""))
    with open(os.path.join(DIR, "extract.csv"), "w", newline="", encoding="utf8") as f:
        cols = ["project", "doc_type", "letter", "era", "fuel", "to", "http", "study_year",
                "n_overload_records", "n_overloaded_facilities", "overload_ac", "overload_dc",
                "n_voltage_violation_statements", "n_upgrade_ids", "max_total_cost", "contingency_types",
                "upgrade_classes"]
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        for r in results:
            x = r.get("extract", {})
            w.writerow(dict(project=r["project"], doc_type=r["doc_type"], letter=r["letter"],
                            era=era_of(r["letter"]), fuel=r["fuel"], to=r["to"], http=r["http"],
                            study_year=x.get("study_year"), n_overload_records=x.get("n_overload_records"),
                            n_overloaded_facilities=x.get("n_overloaded_facilities"),
                            overload_ac=x.get("overload_ac"), overload_dc=x.get("overload_dc"),
                            n_voltage_violation_statements=x.get("n_voltage_violation_statements"),
                            n_upgrade_ids=x.get("n_upgrade_ids"), max_total_cost=x.get("max_total_cost"),
                            contingency_types=json.dumps(x.get("overload_contingency_types", {})),
                            upgrade_classes=json.dumps(x.get("upgrade_classes", {}))))
    summary = summarise(results, index)
    with open(OUT, "w") as f:
        json.dump(dict(case="pjm_study_reports", xml=XML, delay_s=DELAY, seed=SEED, summary=summary,
                       reports=results), f, indent=1)
    print(json.dumps(summary["access"]))


def summarise(results, index):
    ok = [r for r in results if r["http"] == 200 and "extract" in r]
    acc = Counter(f"{r['doc_type']}:{r['http']}" for r in results)
    out = dict(
        index_urls=len(index),
        index_by_type=dict(Counter(r["doc_type"] for r in index)),
        access=dict(attempted=len(results), downloaded_and_parsed=len(ok), by_type_and_http=dict(acc)),
        sample_eras=dict(Counter(era_of(r["letter"]) or "tc2" for r in ok)),
        sample_fuels=dict(Counter(fuel_group(r["fuel"]) for r in ok)),
        sample_tos=dict(Counter(r["to"] for r in ok)),
        study_years=sorted({r["extract"]["study_year"] for r in ok if r["extract"]["study_year"]}),
    )
    for kind in sorted({r["doc_type"] for r in ok}):
        rs = [r["extract"] for r in ok if r["doc_type"] == kind]
        ct, up, pc = Counter(), Counter(), Counter()
        for x in rs:
            ct.update(x["overload_contingency_types"])
            up.update(x["upgrade_classes"])
            pc.update(x["nerc_pcodes_in_names"])
        costs = [x["max_total_cost"] for x in rs if x["max_total_cost"]]
        nfac = [x["n_overloaded_facilities"] for x in rs]
        lag = [r["extract"]["study_year"] - int(r["submitted"].split("/")[-1]) for r in ok
               if r["doc_type"] == kind and r["extract"]["study_year"] and r["submitted"]]
        out[kind] = dict(
            n=len(rs),
            latest_report_year_minus_submission_year=dict(
                n=len(lag), median=float(np.median(lag)) if lag else None,
                min=int(min(lag)) if lag else None, max=int(max(lag)) if lag else None),
            reports_with_thermal_overloads=sum(x["n_overload_records"] > 0 for x in rs),
            reports_no_records_but_states_no_violations=sum(
                x["n_overload_records"] == 0 and x["n_no_violation_statements"] > 0 for x in rs),
            reports_no_records_and_no_such_statement=sum(
                x["n_overload_records"] == 0 and x["n_no_violation_statements"] == 0 for x in rs),
            overload_loading_pct_max=max([x["max_loading_pct"] for x in rs if x["max_loading_pct"]], default=None),
            reports_with_voltage_violation_statements=sum(x["n_voltage_violation_statements"] > 0 for x in rs),
            overloaded_facilities_median=float(np.median(nfac)) if nfac else None,
            overloaded_facilities_max=int(max(nfac)) if nfac else None,
            overload_records_total=int(sum(x["n_overload_records"] for x in rs)),
            overload_records_ac=int(sum(x["overload_ac"] for x in rs)),
            overload_records_dc=int(sum(x["overload_dc"] for x in rs)),
            voltage_statements_total=int(sum(x["n_voltage_violation_statements"] for x in rs)),
            overload_contingency_types=dict(ct),
            nerc_pcodes_in_contingency_names=dict(pc),
            upgrade_classes=dict(up),
            reports_with_upgrade_ids=sum(x["n_upgrade_ids"] > 0 for x in rs),
            total_cost_n=len(costs),
            total_cost_median=float(np.median(costs)) if costs else None,
            total_cost_p25=float(np.percentile(costs, 25)) if costs else None,
            total_cost_p75=float(np.percentile(costs, 75)) if costs else None,
            total_cost_min=float(min(costs)) if costs else None,
            total_cost_max=float(max(costs)) if costs else None,
            short_circuit_mentioned=sum(x["short_circuit_mentioned"] for x in rs),
            stability_mentioned=sum(x["stability_mentioned"] for x in rs),
        )
    return out


if __name__ == "__main__":
    main()
