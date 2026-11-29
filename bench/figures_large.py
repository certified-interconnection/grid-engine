"""Figure: seconds per outage case against grid size, log scale, from results/scaling_<case>.json.

Bars are unfilled and hatched, values are marked with x, lines are black on a transparent background and the font
is monospace, as the study figures require. One panel, summer peak, P1 outages, Power Grid Model batch. Cases whose
scaling file is missing are left out and named in the caption.

Usage: python bench/figures_large.py -> results/figure_scaling.svg
"""
import json
import os

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

SIZES = ["case118", "case300", "case_ACTIVSg2000", "case_ACTIVSg10k", "case_ACTIVSg25k"]
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")


def main():
    labels, bus, ms = [], [], []
    for c in SIZES:
        p = os.path.join(ROOT, "results", f"scaling_{c}.json")
        if not os.path.exists(p):
            print("missing", p)
            continue
        r = json.load(open(p))
        s = r["seasons"]["summer_peak"]
        labels.append(c.replace("case_", "").replace("case", ""))
        bus.append(r["n_bus"])
        ms.append(s["ms_per_case"])
        print(c, r["n_bus"], s["ms_per_case"], "ms/case", s["n"])

    fig, ax = plt.subplots(figsize=(7.2, 4.4))
    x = np.arange(len(bus))
    ax.bar(x, ms, width=0.6, facecolor="none", edgecolor="black", hatch="///", linewidth=1.0, zorder=2)
    ax.plot(x, ms, color="black", linewidth=1.0, zorder=3)
    ax.plot(x, ms, "x", color="black", markersize=8, markeredgewidth=1.4, zorder=4)
    for xi, v in zip(x, ms):
        ax.annotate(f"{v:g}", (xi, v), textcoords="offset points", xytext=(0, 7), ha="center", fontsize=8,
                    family="monospace")
    ax.set_yscale("log")
    ax.set_xticks(x)
    ax.set_xticklabels([f"{l}\n{b:,} bus" for l, b in zip(labels, bus)], fontsize=8, family="monospace")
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
