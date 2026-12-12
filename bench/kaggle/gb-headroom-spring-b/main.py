import os, shutil, subprocess, sys
subprocess.check_call([sys.executable, "-m", "pip", "install", "-q", "power-grid-model==1.13.217", "matpowercaseframes", "networkx", "openpyxl", "scipy"])
code = "/kaggle/working/code"
subprocess.check_call(["git", "clone", "-q", "--branch", "gb", "--depth", "1", "https://github.com/certified-interconnection/grid-engine.git", code])
subprocess.check_call([sys.executable, "bench/gb_case.py", "--season=spring"], cwd=code)
subprocess.check_call([sys.executable, "bench/gb_headroom.py", "--sites=40", "--first=40", "--cap=6000", "--budget=39000", "--dfax=0.05", "--season=spring"], cwd=code)
os.makedirs("/kaggle/working/results", exist_ok=True)
for f in os.listdir(code + "/results"):
    if f.startswith("gb_"):
        shutil.copy(os.path.join(code, "results", f), "/kaggle/working/results/" + f)
shutil.rmtree(code, ignore_errors=True)
