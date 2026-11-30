"""Print the tables of RESULT_LARGE.md straight from the committed results files.

Every number in the report is read from a results/*.json written by bench/engine_scaling.py,
bench/validate_pypower_large.py, bench/queue_study_large.py (merged by bench/merge_queue_large.py) or
bench/large_probe.py, so the report can be re-derived without re-running the studies:

  python bench/report_large.py
"""
import json
import os

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "results")
CASES = ["case118", "case300", "case_ACTIVSg2000", "case_ACTIVSg10k", "case_ACTIVSg25k"]
SEASONS = ["summer_peak", "winter_peak", "light_load"]


def load(name):
    p = os.path.join(ROOT, name)
    return json.load(open(p)) if os.path.exists(p) else None


def scaling():
    print("| case | bus | P1 outages | run | sampled | season | ms per case | secure share | incremental share |")
    print("|---|---|---|---|---|---|---|---|---|")
    for c in CASES:
        r = load(f"scaling_{c}.json")
        if r is None:
            print(f"| {c} | | not run | | | | | | |")
            continue
        if "failed" in r:
            print(f"| {c} | {r.get('n_bus')} | {r.get('p1_count')} | 0 | | all | no solution: "
                  f"{r['failed']['error']} | | |")
            continue
        for s in SEASONS:
            v = r["seasons"].get(s, {})
            if "failed" in v:
                print(f"| {c} | {r['n_bus']} | {r['p1_count']} | | | {s} | failed: {v['failed']['error']} | | |")
                continue
            print(f"| {c} | {r['n_bus']} | {r['p1_count']} | {r['p1_run']} | {r['p1_sampled']} | {s} | "
                  f"{v.get('ms_per_case')} | {v.get('secure_share')} | {v.get('secure_incremental_share')} |")
        print()


def validate():
    print("| case | P1 count | outages compared | max voltage difference (pu) | max angle difference (deg) | "
          "converged one side only |")
    print("|---|---|---|---|---|---|")
    for c in CASES:
        r = load(f"validate_pypower_large_{c}.json")
        if r is None:
            continue
        if "failed" in r:
            print(f"| {c} | {r.get('p1_count')} | 0 | engine build failed: {r['failed']['error']} | | |")
            continue
        dv = (r.get("max_dv") or {}).get("1.0")
        da = (r.get("max_dangle_deg") or {}).get("1.0")
        only = (r.get("converged_pgm_only", 0), r.get("converged_pypower_only", 0), r.get("converged_neither", 0))
        print(f"| {c} | {r.get('p1_count')} | {r.get('compared')} | {dv:.2e} | {da:.2e} | "
              f"{only[0]} / {only[1]} / {only[2]} |")
    print()


def queue():
    q = load("queue_large_case_ACTIVSg2000.json")
    if q is None:
        print("queue study: not run")
        return
    cs = q["clusters"]
    req = sum(c["sum_mw"] for c in cs)
    adm = sum(c["admitted_mw"] for c in cs)
    rounds = sum(c["rounds_used"] for c in cs)
    ncase = q["p1_count"] + 1
    print("| quantity | value |")
    print("|---|---|")
    print(f"| clusters | {len(cs)} |")
    print(f"| P1 outages in every full re-check | {q['p1_count']} |")
    print(f"| AC cases per full re-check (base plus every P1 outage) | {ncase} |")
    print(f"| full re-checks run (rounds over all clusters) | {rounds} |")
    print(f"| AC cases solved in the full re-checks | {rounds * ncase} |")
    print(f"| requested MW | {req:.1f} |")
    print(f"| admitted MW | {adm:.1f} |")
    print(f"| admitted share | {adm / req:.4f} |")
    print(f"| clusters where nothing fits | {sum(1 for c in cs if c['admitted_mw'] == 0)} |")
    print(f"| clusters whose final answer passed the full P1 re-check | "
          f"{sum(1 for c in cs if c['recheck_full'])} of {len(cs)} |")
    print(f"| study wall seconds | {q.get('wall_seconds')} |")
    print(f"| rating rule | {q.get('ratings')} |")
    print()


if __name__ == "__main__":
    print("## Engine scaling\n")
    scaling()
    print("## PYPOWER cross-check\n")
    validate()
    print("## Queue study\n")
    queue()
