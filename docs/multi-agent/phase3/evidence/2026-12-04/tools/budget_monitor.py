"""Run a command under the approved Ollama budget and record peak resources.

Usage: python budget_monitor.py OUT.json MAX_SECONDS MIN_FREE_RAM_PCT -- cmd args...
Kills the command if host free RAM drops below the floor or wall time is exceeded.
Windows-only (ctypes + tasklist + nvidia-smi); stdlib only.
"""
import ctypes, json, subprocess, sys, time, datetime


class MEM(ctypes.Structure):
    _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong)] + [
        (n, ctypes.c_ulonglong) for n in ("total", "avail", "tpf", "apf", "tv", "av", "aev")]


def free_ram():
    m = MEM(); m.dwLength = ctypes.sizeof(MEM)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
    return m.avail, m.total


def cpu_times():
    i, k, u = (ctypes.c_ulonglong() for _ in range(3))
    ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(i), ctypes.byref(k), ctypes.byref(u))
    return i.value, k.value + u.value  # kernel time includes idle


def ollama_rss():
    out = subprocess.run(["tasklist", "/fo", "csv", "/nh"], capture_output=True, text=True).stdout
    total = 0
    for line in out.splitlines():
        cols = [c.strip('"') for c in line.split('","')]
        if cols and cols[0].lower().startswith("ollama"):
            total += int(cols[-1].replace(" K", "").replace(",", "").replace("\xa0", "").replace('"', "")) * 1024
    return total


def vram_mib():
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=5).stdout
        return int(out.split()[0])
    except Exception:
        return None


def main():
    out_path, max_s, floor = sys.argv[1], float(sys.argv[2]), float(sys.argv[3])
    cmd = sys.argv[sys.argv.index("--") + 1:]
    avail, total = free_ram()
    pre = avail / total * 100
    rec = {"command": cmd, "started": datetime.datetime.now().astimezone().isoformat(), "budget": {
        "max_seconds": max_s, "min_free_ram_pct": floor, "max_vram_mib": 4096},
        "preflight_free_ram_pct": round(pre, 1), "samples": []}
    if pre < floor:
        rec.update(aborted="preflight free RAM below floor", exit_code=None)
        json.dump(rec, open(out_path, "w"), indent=1); print(rec["aborted"]); sys.exit(3)
    proc = subprocess.Popen(cmd)
    start = time.monotonic(); last = cpu_times(); aborted = None
    while proc.poll() is None:
        time.sleep(1)
        now = cpu_times(); idle, busy = now[0] - last[0], now[1] - last[1]; last = now
        avail, total = free_ram()
        s = {"t": round(time.monotonic() - start, 1), "free_ram_pct": round(avail / total * 100, 1),
             "cpu_pct": round(100 * (1 - idle / busy), 1) if busy else None,
             "ollama_rss_mib": ollama_rss() // 2**20, "vram_mib": vram_mib()}
        rec["samples"].append(s)
        if s["free_ram_pct"] < floor:
            aborted = f"free RAM {s['free_ram_pct']}% below {floor}% floor"
        elif s["t"] > max_s:
            aborted = f"wall time over {max_s}s"
        if aborted:
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True)
            break
    rec["exit_code"] = proc.wait(); rec["aborted"] = aborted
    rec["elapsed_s"] = round(time.monotonic() - start, 1)
    sm = rec["samples"]
    def peak(k, f=max):
        vals = [x[k] for x in sm if x[k] is not None]
        return f(vals) if vals else None
    rec["peaks"] = {"min_free_ram_pct": peak("free_ram_pct", min), "max_cpu_pct": peak("cpu_pct"),
                    "max_ollama_rss_mib": peak("ollama_rss_mib"), "max_vram_mib": peak("vram_mib")}
    rec["within_budget"] = aborted is None and (rec["peaks"]["max_vram_mib"] or 0) <= 4096
    json.dump(rec, open(out_path, "w"), indent=1)
    print(json.dumps({k: rec[k] for k in ("exit_code", "aborted", "elapsed_s", "peaks", "within_budget",
                                          "preflight_free_ram_pct")}))
    sys.exit(rec["exit_code"] if rec["exit_code"] is not None else 1)


if __name__ == "__main__":
    main()
