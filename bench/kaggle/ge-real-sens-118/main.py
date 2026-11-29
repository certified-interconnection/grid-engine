import glob, os, shutil, subprocess, sys, tarfile
subprocess.check_call([sys.executable, "-m", "pip", "install", "-q", "power-grid-model==1.13.217", "matpowercaseframes", "networkx"])
src = glob.glob("/kaggle/input/ge-real-src/src.tar.gz")[0]
code = "/kaggle/working/code"
os.makedirs(code, exist_ok=True)
with tarfile.open(src) as t:
    t.extractall(code, filter="data")
subprocess.check_call([sys.executable, "bench/sensitivity_study.py", "case118", "all", "--buses", "30", "--clusters", "8",
                       "--nproc", str(os.cpu_count())], cwd=code)
os.makedirs("/kaggle/working/results", exist_ok=True)
for f in sorted(os.listdir(code + "/results")):
    if f.startswith(("sensitivity_", "partial_sensitivity_")):
        shutil.copy(os.path.join(code + "/results", f), "/kaggle/working/results/" + f)
