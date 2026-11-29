import os, subprocess, sys, shutil
subprocess.check_call([sys.executable, "-m", "pip", "install", "-q", "power-grid-model==1.13.217", "matpowercaseframes", "networkx"])
src = None
for root, dirs, files in os.walk("/kaggle/input"):
    if "gridengine" in dirs and "bench" in dirs:
        src = root; break
code = "/kaggle/working/code"; shutil.copytree(src, code, dirs_exist_ok=True)
subprocess.check_call([sys.executable, "bench/breaker_study.py", "case_ACTIVSg2000"], cwd=code)
os.makedirs("/kaggle/working/results", exist_ok=True)
for f in sorted(os.listdir(code + "/results")):
    if f.startswith("breaker_"):
        shutil.copy(os.path.join(code + "/results", f), "/kaggle/working/results/" + f)
