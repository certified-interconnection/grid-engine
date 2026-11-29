import os, subprocess, sys, shutil
subprocess.check_call([sys.executable, "-m", "pip", "install", "-q", "power-grid-model==1.13.217", "matpowercaseframes", "networkx"])
src = None
for root, dirs, files in os.walk("/kaggle/input"):
    if "gridengine" in dirs and "bench" in dirs:
        src = root; break
code = "/kaggle/working/code"; shutil.copytree(src, code, dirs_exist_ok=True)
subprocess.check_call([sys.executable, "bench/sensitivity_study.py", "case118", "all", "--buses", "30", "--clusters", "5",
                       "--nproc", str(os.cpu_count())], cwd=code)
os.makedirs("/kaggle/working/results", exist_ok=True)
for f in sorted(os.listdir(code + "/results")):
    if f.startswith(("sensitivity_", "partial_sensitivity_")):
        shutil.copy(os.path.join(code + "/results", f), "/kaggle/working/results/" + f)
