"""Kaggle runner for the generalization runs (IEEE 300, Texas 2,000). The private dataset
sehajrsingh/ge-texas-src holds src.zip of the repo; it is extracted to /kaggle/working/code and the commands of one
plan from bench/kaggle/gen/plans.json run in order inside that folder, so result files written so far survive a
timeout. The plan name is the first line of PLAN below (each kernel folder holds a copy of this file with its own
PLAN)."""
import json, os, subprocess, sys, shutil, zipfile
PLAN = "tx_clusters"
subprocess.check_call([sys.executable, "-m", "pip", "install", "-q", "power-grid-model==1.13.217",
                       "matpowercaseframes", "networkx", "scipy"])
src = None
for root, dirs, files in os.walk("/kaggle/input"):
    if "src.zip" in files:
        src = os.path.join(root, "src.zip"); break
    if "gridengine" in dirs and "bench" in dirs:      # dataset versions that kept the folders
        src = root; break
code = "/kaggle/working/code"
if src and src.endswith(".zip"):
    os.makedirs(code, exist_ok=True)
    with zipfile.ZipFile(src) as z:
        z.extractall(code)
else:
    shutil.copytree(src, code, dirs_exist_ok=True)
steps = json.load(open(os.path.join(code, "bench/kaggle/gen/plans.json")))[PLAN]
n = str(os.cpu_count())
for s in steps:
    cmd = [sys.executable] + [a.replace("{n}", n) for a in s]
    print("RUN", " ".join(cmd), flush=True)
    rc = subprocess.call(cmd, cwd=code)
    print("EXIT", rc, flush=True)
    os.makedirs("/kaggle/working/results", exist_ok=True)
    for f in os.listdir(os.path.join(code, "results")):
        if f.endswith(".json"):
            shutil.copy(os.path.join(code, "results", f), "/kaggle/working/results/" + f)
