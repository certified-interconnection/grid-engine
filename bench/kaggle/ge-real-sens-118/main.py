import glob, os, shutil, subprocess, sys, zipfile
subprocess.check_call([sys.executable, "-m", "pip", "install", "-q", "power-grid-model==1.13.217", "matpowercaseframes", "networkx"])
code = "/kaggle/working/code"
os.makedirs(code, exist_ok=True)
for z in glob.glob("/kaggle/input/ge-real-src/*.zip"):
    with zipfile.ZipFile(z) as f:
        f.extractall(code)
src = None
for root, dirs, files in os.walk("/kaggle/input"):
    if "gridengine" in dirs and "bench" in dirs:
        src = root
        break
if src:
    shutil.copytree(src, code, dirs_exist_ok=True)
assert os.path.isdir(os.path.join(code, "gridengine")), "gridengine not found: " + str(os.listdir("/kaggle/input/ge-real-src"))
subprocess.check_call([sys.executable, "bench/sensitivity_study.py", "case118", "all", "--buses", "30", "--clusters", "8",
                       "--nproc", str(os.cpu_count())], cwd=code)
os.makedirs("/kaggle/working/results", exist_ok=True)
for f in sorted(os.listdir(code + "/results")):
    if f.startswith(("sensitivity_", "partial_sensitivity_")):
        shutil.copy(os.path.join(code + "/results", f), "/kaggle/working/results/" + f)
shutil.rmtree(code, ignore_errors=True)   # keep the kernel output small: only the results
