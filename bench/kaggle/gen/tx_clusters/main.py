"""Kaggle runner for the generalization runs (IEEE 300, Texas 2,000). The private dataset
sehajrsingh/ge-texas-src holds src.zip of the repo; it is extracted to /kaggle/working/code and the commands of one
plan from bench/kaggle/gen/plans.json run in order inside that folder.

Every results/*.json written by a step is copied to /kaggle/working/results (the folder `kaggle kernels output`
downloads) by a background thread every 30 s and again after every step, so a run cut off by the time limit still
leaves its finished and in-progress files. A failed step is reported and the next one still runs. The plan name is the
first line of PLAN below (each kernel folder holds a copy of this file with its own PLAN)."""
import json, os, shutil, subprocess, sys, threading, time, zipfile
PLAN = "tx_clusters"
OUT = "/kaggle/working/results"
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
os.makedirs(OUT, exist_ok=True)
RES = os.path.join(code, "results")


def mirror():
    """Copy every results file of the code folder into /kaggle/working/results."""
    try:
        os.makedirs(RES, exist_ok=True)
        for f in os.listdir(RES):
            if f.endswith(".json"):
                shutil.copy(os.path.join(RES, f), os.path.join(OUT, f))
    except OSError as e:
        print("MIRROR FAILED", e, flush=True)


def loop():
    while True:
        mirror()
        time.sleep(30)


threading.Thread(target=loop, daemon=True).start()
steps = json.load(open(os.path.join(code, "bench/kaggle/gen/plans.json")))[PLAN]
n = str(os.cpu_count())
rcs = []
for s in steps:
    cmd = [sys.executable] + [a.replace("{n}", n) for a in s]
    print("RUN", " ".join(cmd), flush=True)
    rcs.append(subprocess.call(cmd, cwd=code))
    print("EXIT", rcs[-1], flush=True)
    mirror()
mirror()
print("STEP EXIT CODES", rcs, flush=True)
