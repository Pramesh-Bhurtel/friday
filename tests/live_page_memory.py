"""Memory with everything loaded and the page open (practice mode, own browser profile)."""
import shutil, subprocess, sys, tempfile, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))
import psutil
from ultron import config, llm
from ultron.assistant import Assistant
from ultron.server import PageServer
from ultron.session import Session
config.SETTINGS_FILE = config.PROJECT / ".cache" / "check-settings.json"
free = lambda: (time.sleep(2), llm.free_ram_mb())[1]
print("nothing loaded: free", free()); bot = Assistant(); s = Session(bot, lambda t: print("  ", t)); w = PageServer(s)
print("page server on: free", free())
s.typed("why is the sky blue"); bot.speaker.wait(); bot.listener.load(); a = free(); print("AI + voice + hearing: free", a, "| GPU used", 6141 - llm.free_gpu_mb(), "|", bot._memory())
tmp = tempfile.mkdtemp(prefix="ultron-page-")
edge = subprocess.Popen(["C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe", "--headless=new", "--no-first-run", "--remote-debugging-port=0", "--user-data-dir=" + tmp, "--window-size=1200,860", w.link()])
try:
    time.sleep(5); tree = [edge_p := psutil.Process(edge.pid), *edge_p.children(recursive=True)]
    def cpu(sec=4):
        t0 = sum(sum(p.cpu_times()[:2]) for p in tree if p.is_running()); time.sleep(sec); return (sum(sum(p.cpu_times()[:2]) for p in tree if p.is_running()) - t0) / sec / psutil.cpu_count() * 100
    print("page connected:", w._streams == 1, "| page open, whole extra browser: free", free(), "| GPU used", 6141 - llm.free_gpu_mb())
    for p in tree:
        try:
            kind = next((c[7:] for c in p.cmdline() if c.startswith("--type=")), "main"); url = "" 
            if kind == "renderer": print("   page tab process:", p.memory_info().rss >> 20, "MB in use,", p.memory_full_info().uss >> 20, "MB of its own")
        except psutil.Error: pass
    print("   whole browser, own memory:", sum(p.memory_full_info().uss for p in tree if p.is_running()) >> 20, "MB")
    print(f"   processor use: idle {cpu():.1f}%", end=""); s._set("thinking"); print(f", animating {cpu():.1f}%"); s._set("idle")
    s.typed("shut down"); bot.speaker.wait(); time.sleep(1); print("   practice approval by click:", s.snapshot()["state"], end=" -> "); s.clicked(s._pending.id); print(s.log[-1]["text"])
finally:
    for p in tree: 
        try: p.kill()
        except psutil.Error: pass
    w.close(); s.close(); config.SETTINGS_FILE.unlink(missing_ok=True); time.sleep(1); shutil.rmtree(tmp, ignore_errors=True)
print("closed: free", free())
