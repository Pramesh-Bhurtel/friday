"""Starts the real Friday with all parts, then closes it each way and looks for leftovers.
Your browser isn't opened, and no risky action is approved. About a minute."""
import os, subprocess, sys, time, psutil
from pathlib import Path
ROOT = Path(__file__).parent.parent; sys.path.insert(0, str(ROOT))
from ultron import llm
RUN = "import os,sys,tempfile,pathlib; from ultron import config; config.SETTINGS_FILE=pathlib.Path(tempfile.mkdtemp())/'s.json'; os.startfile=lambda u: print('LINK',flush=True); sys.argv=['ultron','--page']; from ultron.__main__ import main; main()"
bad = 0
def family(p):
    try: return [p] + p.children(recursive=True)
    except psutil.NoSuchProcess: return []
def check(name, ok, more=""):
    global bad; bad += not ok; print("ok  " if ok else "FAIL", name, more, flush=True)
def start():
    p = subprocess.Popen([sys.executable, "-c", RUN], cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace", creationflags=subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW)
    import threading; p.out = []; threading.Thread(target=lambda: [p.out.append(l.rstrip()) for l in p.stdout], daemon=True).start(); return p
def until(f, s):
    end = time.monotonic() + s
    while time.monotonic() < end:
        if f(): return True
        time.sleep(0.1)
    return False
def tell(p, t): p.stdin.write(t + "\n"); p.stdin.flush()
def said(p, t): return any(t in l for l in p.out)
def mb(ps):
    n = 0
    for q in ps:
        try: n += q.memory_info().rss >> 20
        except psutil.Error: pass
    return n
print("free before:", llm.free_ram_mb(), "MB")
for how in ("quit", "crash"):
    p = start(); me = psutil.Process(p.pid)
    check("opens with its page", until(lambda: said(p, "LINK"), 20)); check("practice mode, wake word off", said(p, "PRACTICE MODE") and said(p, "Wake word: off")); print("    note:", [l for l in p.out if "NOTE" in l])
    base = mb(family(me)); f0 = llm.free_ram_mb()
    if how == "quit":
        q = subprocess.run([sys.executable, "-m", "ultron"], cwd=ROOT, stdin=subprocess.DEVNULL, capture_output=True, text=True); check("second copy only calls the first", "already open" in q.stdout and until(lambda: sum("LINK" in l for l in p.out) == 2, 5))
    tell(p, "mute voice"); tell(p, "wake word on"); on = until(lambda: said(p, "wake word is on"), 20); check("wake word turns on", on, "" if on else p.out[-3:])
    time.sleep(3); fam = family(me); k = next((x for x in fam if "ultron.wake_worker" in " ".join(x.cmdline())), None)
    if k: others = [x for x in fam if x.pid != k.pid]; [x.cpu_percent() for x in fam]; time.sleep(5); print(f"    wake word running: {k.memory_info().rss >> 20} MB, CPU {k.cpu_percent() / os.cpu_count():.1f}% helper + {sum(x.cpu_percent() for x in others) / os.cpu_count():.1f}% rest of the whole PC; Friday total {mb(fam)} MB (was {base}); free {f0} -> {llm.free_ram_mb()} MB")
    if how == "quit": tell(p, "why is the sky blue"); check("AI answers", until(lambda: any(l.startswith("Friday:") and "blue" in l.lower() for l in p.out), 60), p.out[-1][:90]); print(f"    with the AI too: free {llm.free_ram_mb()} MB")
    fam = family(me); print("    parts running:", len(fam))
    tell(p, "quit") if how == "quit" else me.kill()
    gone, alive = psutil.wait_procs(fam, timeout=20); check(f"after {how}: every part is gone", not alive, [a.name() for a in alive]); time.sleep(1); print("    free after:", llm.free_ram_mb(), "MB")
    print("    last lines:", p.out[-3:])
print("ALL OK" if not bad else f"{bad} FAILED"); sys.exit(bool(bad))
