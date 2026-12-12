import os, shutil, subprocess, sys
subprocess.check_call([sys.executable, "-m", "pip", "install", "-q", "power-grid-model==1.13.217", "matpowercaseframes", "networkx", "openpyxl", "scipy"])
code = "/kaggle/working/code"
subprocess.check_call(["git", "clone", "-q", "--branch", "gb", "--depth", "1", "https://github.com/certified-interconnection/grid-engine.git", code])
for s in ["winter", "spring", "summer", "autumn"]:
    subprocess.check_call([sys.executable, "bench/gb_case.py", f"--season={s}"], cwd=code)
subprocess.check_call([sys.executable, "bench/gb_certify_or_defer.py", "0.05"], cwd=code)
os.makedirs("/kaggle/working/results", exist_ok=True)
shutil.copy(os.path.join(code, "results", "gb_certify_or_defer.json"), "/kaggle/working/results/")
shutil.rmtree(code, ignore_errors=True)
