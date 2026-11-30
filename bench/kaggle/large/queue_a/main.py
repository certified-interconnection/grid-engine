"""Kaggle runner for the large-grid runs (ACTIVSg10k, ACTIVSg25k and the smaller grids it is compared with).

Copies the source from the private dataset sehajrsingh/ge-large-src into /kaggle/working/code, then runs the steps of
one plan from bench/kaggle/large/plans.json in order, inside /kaggle/working so the result files written so far
survive an 11-hour timeout. The plan name is the first line of PLAN below (each kernel folder holds a copy of this
file with its own PLAN).

Results are copied to /kaggle/working/results after every step and printed at the end, so the kernel log alone is
enough to recover a number if the output files cannot be downloaded.
"""
import json
import os
import subprocess
import sys
import shutil

PLAN = "queueA"

subprocess.check_call([sys.executable, "-m", "pip", "install", "-q", "power-grid-model==1.13.217",
                       "matpowercaseframes", "networkx", "pypower", "scipy"])
src = None
for root, dirs, files in os.walk("/kaggle/input"):
    if "gridengine" in dirs and "bench" in dirs:
        src = root
        break
assert src, "no source tree in /kaggle/input"
code = "/kaggle/working/code"
shutil.copytree(src, code, dirs_exist_ok=True)
print("source", src, "cpus", os.cpu_count(), flush=True)

steps = json.load(open(os.path.join(code, "bench/kaggle/large/plans.json")))[PLAN]
for s in steps:
    cmd = [sys.executable] + s
    print("RUN", " ".join(cmd), flush=True)
    rc = subprocess.call(cmd, cwd=code)
    print("EXIT", rc, flush=True)
    os.makedirs("/kaggle/working/results", exist_ok=True)
    src_results = os.path.join(code, "results")
    if os.path.isdir(src_results):
        for f in os.listdir(src_results):
            if f.endswith((".json", ".svg")):
                shutil.copy(os.path.join(src_results, f), "/kaggle/working/results/" + f)

print("RESULTS", flush=True)
for f in sorted(os.listdir("/kaggle/working/results")):
    p = "/kaggle/working/results/" + f
    print("=== ", f, os.path.getsize(p), flush=True)
    if f.endswith(".json") and os.path.getsize(p) < 40000:
        print(open(p).read(), flush=True)
