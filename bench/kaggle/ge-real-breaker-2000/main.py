import glob, os, shutil, subprocess, sys, tarfile
subprocess.check_call([sys.executable, "-m", "pip", "install", "-q", "power-grid-model==1.13.217", "matpowercaseframes", "networkx"])
src = glob.glob("/kaggle/input/ge-real-src/src.tar.gz")[0]
code = "/kaggle/working/code"
os.makedirs(code, exist_ok=True)
with tarfile.open(src) as t:
    t.extractall(code, filter="data")
subprocess.check_call([sys.executable, "bench/breaker_study.py", "case_ACTIVSg2000"], cwd=code)
os.makedirs("/kaggle/working/results", exist_ok=True)
for f in sorted(os.listdir(code + "/results")):
    if f.startswith("breaker_"):
        shutil.copy(os.path.join(code + "/results", f), "/kaggle/working/results/" + f)
