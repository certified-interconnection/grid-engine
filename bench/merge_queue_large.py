"""Merge partial cluster-study result files of the same grid into one, without touching any measured number.

A 20-cluster run on a 10,000 bus grid can exceed one Kaggle session, so clusters are run in two kernels with
different `first_cluster` values. Both kernels solve the same cached baseline of the full P1 set and write the same
fields, so the merged file is the concatenation of the cluster records, sorted by seed and de-duplicated by seed.
Every other field is checked to be identical first: a mismatch means the two runs did not study the same grid,
season, ratings or queue, and the script stops instead of mixing them.

Usage: python bench/merge_queue_large.py <case> <part1.json> <part2.json> [...] -> results/queue_large_<case>.json
"""
import json
import os
import sys

CASE = sys.argv[1]
PARTS = sys.argv[2:]
OUT = f"results/queue_large_{CASE}.json"
CHECK = ("case", "season", "n_bus", "p1_count", "ratings", "q_limits", "power_grid_model", "n_screen", "chunk",
         "recheck")


def main():
    parts = [json.load(open(p)) for p in PARTS]
    first = parts[0]
    for p, path in zip(parts[1:], PARTS[1:]):
        for k in CHECK:
            if p.get(k) != first.get(k):
                raise SystemExit(f"{path}: field {k!r} differs ({p.get(k)!r} vs {first.get(k)!r}); not merging")
        if p.get("queue") != first.get("queue"):
            raise SystemExit(f"{path}: the queue parameters differ; not merging")
    clusters = {}
    for p in parts:
        for c in p["clusters"]:
            clusters[int(c["seed"])] = c            # the same seed twice is the same cluster, measured twice
    out = dict(first)
    out["clusters"] = [clusters[k] for k in sorted(clusters)]
    out["merged_from"] = [os.path.basename(p) for p in PARTS]
    out["n_clusters"] = len(out["clusters"])
    out["wall_seconds"] = round(sum(float(p.get("wall_seconds", 0.0)) for p in parts), 1)
    os.makedirs("results", exist_ok=True)
    json.dump(out, open(OUT, "w"), indent=1, default=float)
    print("wrote", OUT, "with", out["n_clusters"], "clusters from", len(parts), "files")
    for c in out["clusters"]:
        print(" seed", c["seed"], "requests", len(c["requests"]), "MW", c["sum_mw"], "admitted", c.get("admitted_mw"),
              "full re-check", c.get("recheck_full"), "rounds", c.get("rounds_used"), flush=True)


if __name__ == "__main__":
    main()
