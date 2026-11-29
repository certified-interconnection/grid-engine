"""Figure: seconds per outage case against grid size, log scale, from results/scaling_<case>.json.

Bars are unfilled and hatched, values are marked with x, lines are black on a transparent background and the font
is monospace, as the study figures require. One panel, summer peak, P1 outages, Power Grid Model batch. A grid whose
scaling file is missing, or whose file records that Power Grid Model could not solve the published case, keeps its
place on the axis with no bar and a note, so nothing is drawn that was not measured.

Usage: python bench/figures_large.py -> results/figure_scaling.svg
"""
import json
import os

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

SIZES = [("case118", 118), ("case300", 300), ("case_ACTIVSg2000", 2000), ("case_ACTIVSg10k", 10000),
         ("case_ACTIVSg25k", 25000)]
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")


def main():
    x = np.arange(len(SIZES))
    ms, ncase, missing = [], [], []
    for i, (c, bus) in enumerate(SIZES):
        p = os.path.join(ROOT, "results", f"scaling_{c}.json")
        if not os.path.exists(p):
            ms.append(np.nan)
            ncase.append(0)
            missing.append((i, "not run"))
            continue
        r = json.load(open(p))
        s = r.get("seasons", {}).get("summer_peak", {})
        if "failed" in r or "ms_per_case" not in s:
            ms.append(np.nan)
            ncase.append(0)
            why = "no AC solution in PGM " + str(r.get("power_grid_model", ""))
            missing.append((i, why))
            print(c, "unavailable:", why)
            continue
        ms.append(s["ms_per_case"])
        ncase.append(s["n"])
        print(c, r["n_bus"], s["ms_per_case"], "ms/case", s["n"], "cases",
              "sampled" if r.get("p1_sampled") else "all P1", flush=True)

    ms = np.array(ms, float)
    have = np.isfinite(ms)
    fig, ax = plt.subplots(figsize=(7.2, 4.4))
    ax.bar(x[have], ms[have], width=0.6, facecolor="none", edgecolor="black", hatch="///", linewidth=1.0, zorder=2)
    ax.plot(x[have], ms[have], color="black", linewidth=1.0, zorder=3)
    ax.plot(x[have], ms[have], "x", color="black", markersize=8, markeredgewidth=1.4, zorder=4)
    for xi, v, n, s in zip(x[have], ms[have], np.array(ncase)[have], np.array([SIZES[i][1] for i in range(len(SIZES))])[have]):
        ax.annotate(f"{v:g}", (xi, v), textcoords="offset points", xytext=(0, 7), ha="center", fontsize=8,
                    family="monospace")
    for i, why in missing:
        ax.annotate(why + "\n(no bar: nothing measured)", (x[i], 0.02), xycoords=("data", "axes fraction"),
                    ha="center", va="bottom", fontsize=6.5, family="monospace", color="black", rotation=0)
    ax.set_yscale("log")
    ax.set_xticks(x)
    ax.set_xticklabels([f"{c.replace('case_ACTIVSg', 'synthetic ').replace('case', 'IEEE ')}\n{b:,} bus"
                        for c, b in SIZES], fontsize=7.5, family="monospace")
    ax.set_ylabel("milliseconds per outage case (log)", fontsize=9, family="monospace")
    ax.set_xlabel("grid, P1 batch in Power Grid Model, summer peak", fontsize=9, family="monospace")
    ax.set_title("AC contingency screening cost against grid size", fontsize=10, family="monospace")
    ax.grid(True, axis="y", which="both", color="black", linewidth=0.3, alpha=0.35)
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    ax.tick_params(labelsize=8)
    for lb in ax.get_xticklabels() + ax.get_yticklabels():
        lb.set_family("monospace")
    fig.tight_layout()
    fig.savefig(os.path.join(ROOT, "results", "figure_scaling.svg"), format="svg", transparent=True)
    print("wrote results/figure_scaling.svg")


if __name__ == "__main__":
    main()
