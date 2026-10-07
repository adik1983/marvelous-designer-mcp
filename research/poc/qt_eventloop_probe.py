"""Read-only feasibility probe for a persistent MainThread bridge loop.

Question: can a running MD script keep the GUI responsive by pumping Qt's event
loop through ctypes (QCoreApplication::processEvents, exported by MD's bundled
QtCore 6.10.3), so a later bridge could serve many commands from one start
without the per-command Accessibility click? Approach adapted from
larpingvibecoder/clo3d-mcp (verified there on CLO 2026.1 macOS).

Usage: open in MD's Python Editor (or run as plug-in) and Run. For DURATION
seconds, rotate the 3D view / open menus to check responsiveness. Touch
research/poc/qt_eventloop_probe.stop to end early.
Result: research/poc/qt_eventloop_probe.json. The scene is never modified.
"""
import ctypes
import json
import os
import threading
import time
import traceback

ROOT = os.path.dirname(os.path.abspath(globals().get("__file__") or "/Users/adrian/Desktop/Marvelous API/research/poc/x"))
OUT = os.path.join(ROOT, "qt_eventloop_probe.json")
STOP = os.path.join(ROOT, "qt_eventloop_probe.stop")
DURATION = 20.0
TICK = 0.02
SYMBOLS = ("_ZN16QCoreApplication13processEventsE6QFlagsIN10QEventLoop17ProcessEventsFlagEEi",
           "_ZN16QCoreApplication13processEventsE6QFlagsIN10QEventLoop17ProcessEventsFlagEE")
REPORT = {"started": time.time(), "thread": threading.current_thread().name,
          "is_main_thread": threading.current_thread() is threading.main_thread()}


def save():
    tmp = OUT + ".tmp"
    with open(tmp, "w", encoding="utf-8") as stream:
        json.dump(REPORT, stream, indent=2, default=repr)
    os.replace(tmp, OUT)


def load_pump():
    lib = ctypes.CDLL(None)
    for symbol in SYMBOLS:
        fn = getattr(lib, symbol, None)
        if fn is None:
            continue
        fn.restype = None
        if symbol.endswith("Ei"):
            fn.argtypes = [ctypes.c_int, ctypes.c_int]
            return symbol, lambda: fn(0, 5)  # AllEvents, max 5 ms
        fn.argtypes = [ctypes.c_int]
        return symbol, lambda: fn(0)
    return None, None


try:
    import pattern_api, utility_api
    symbol, pump = load_pump()
    REPORT["symbol"] = symbol
    if pump is None:
        REPORT["result"] = "processEvents not resolvable; a persistent loop would freeze MD"
    else:
        if os.path.exists(STOP):
            os.remove(STOP)
        gaps, pump_ms, api_checks = [], [], []
        last = time.time()
        end = last + DURATION
        while time.time() < end and not os.path.exists(STOP):
            t0 = time.time()
            pump()
            t1 = time.time()
            pump_ms.append((t1 - t0) * 1000)
            gaps.append((t0 - last) * 1000)
            last = t1
            if len(pump_ms) % 100 == 0:  # read-only API call between pumps
                api_checks.append({"t": round(t1 - REPORT["started"], 2), "patterns": pattern_api.GetPatternCount(),
                                   "major": utility_api.GetMajorVersion()})
            time.sleep(TICK)
        gaps.sort()
        pump_ms.sort()
        REPORT.update({
            "result": "completed", "iterations": len(pump_ms), "api_checks": api_checks,
            "pump_ms_p50": round(pump_ms[len(pump_ms) // 2], 2) if pump_ms else None,
            "pump_ms_max": round(pump_ms[-1], 2) if pump_ms else None,
            "gap_ms_p95": round(gaps[int(len(gaps) * 0.95)], 2) if gaps else None,
            "stopped_by_file": os.path.exists(STOP),
        })
except Exception:
    REPORT["error"] = traceback.format_exc()[-2000:]
REPORT["finished"] = time.time()
save()
