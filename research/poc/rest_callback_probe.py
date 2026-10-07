"""Read-only feasibility probe for an AX-free, persistent MD bridge.

Question: does rest_api.CallbackRestRequest return immediately and later invoke
the Python callback on MD's MainThread, so that a long-poll chain against the
local broker could replace the per-command Python-Editor click via Accessibility?

Usage:
  1. Terminal: python3 "research/poc/rest_callback_server.py"   (127.0.0.1:47811)
  2. MD: open this file in the Python Editor (or run it as a plug-in) and Run.
  3. While the chain runs (~5 x 2 s), check that the MD GUI stays responsive.
  4. Result: research/poc/rest_callback_probe.json

The scene is never modified. MD API calls are made only from a callback that
runs on the MainThread (read-only version/pattern-count queries).
"""
import json
import os
import threading
import time
import traceback

ROOT = os.path.dirname(os.path.abspath(globals().get("__file__") or "/Users/adrian/Desktop/Marvelous API/research/poc/x"))
OUT = os.path.join(ROOT, "rest_callback_probe.json")
BASE = "http://127.0.0.1:47811"
CHAIN = 5
REPORT = {"started": time.time(), "introspection": {}, "events": [], "errors": []}
KEEP = []  # keep callbacks alive for the native side


def save():
    tmp = OUT + ".tmp"
    with open(tmp, "w", encoding="utf-8") as stream:
        json.dump(REPORT, stream, indent=2, default=repr)
    os.replace(tmp, OUT)


def describe(obj):
    info = {"type": repr(type(obj)), "doc": (getattr(obj, "__doc__", None) or "")[:600]}
    info["members"] = [name for name in dir(obj) if not name.startswith("__")]
    return info


def make_request(method, url, payload=""):
    import ApiTypes
    request = ApiTypes.CloApiRestRequest()
    for field, value in (("method", method), ("url", url), ("payload", payload)):
        try:
            setattr(request, field, value)
        except Exception as exc:  # record the binding's expected type
            REPORT["errors"].append({"set": field, "value": repr(value), "error": repr(exc)})
    return request


def on_response(issued_at, seq):
    def callback(response):
        now = time.time()
        main = threading.current_thread() is threading.main_thread()
        event = {"seq": seq, "thread": threading.current_thread().name, "is_main_thread": main,
                 "latency_s": round(now - issued_at, 3)}
        try:
            event["responseCode"] = getattr(response, "responseCode", None)
            buffer = getattr(response, "buffer", None)
            event["buffer_type"] = repr(type(buffer))
            event["buffer_head"] = (buffer.decode("utf-8", "replace") if isinstance(buffer, (bytes, bytearray)) else str(buffer))[:300]
            event["header_type"] = repr(type(getattr(response, "header", None)))
            if main:  # read-only API use only when it is provably safe
                import utility_api, pattern_api
                event["api_in_callback"] = {"major": utility_api.GetMajorVersion(),
                                            "pattern_count": pattern_api.GetPatternCount()}
        except Exception:
            event["error"] = traceback.format_exc()[-1500:]
        REPORT["events"].append(event)
        save()
        if seq < CHAIN:
            issue(seq + 1)  # chain the next long-poll from inside the callback
        else:
            REPORT["finished"] = time.time()
            save()
    return callback


def issue(seq):
    import rest_api
    issued_at = time.time()
    callback = on_response(issued_at, seq)
    KEEP.append(callback)
    try:
        rest_api.CallbackRestRequest(make_request("GET", BASE + "/poll?seq=" + str(seq)), callback)
        REPORT["events"].append({"issue": seq, "call_returned_after_s": round(time.time() - issued_at, 3),
                                 "thread": threading.current_thread().name})
    except Exception:
        REPORT["errors"].append({"issue": seq, "error": traceback.format_exc()[-1500:]})
    save()


try:
    import ApiTypes, rest_api
    REPORT["introspection"] = {
        "rest_api": {name: (getattr(rest_api, name).__doc__ or "")[:600] for name in dir(rest_api) if not name.startswith("_")},
        "CloApiRestRequest": describe(ApiTypes.CloApiRestRequest),
        "CloApiRestResponse": describe(ApiTypes.CloApiRestResponse),
        "default_request_fields": {},
    }
    sample = ApiTypes.CloApiRestRequest()
    for field in ("method", "url", "header", "payload", "formData", "attachements"):
        try:
            value = getattr(sample, field)
            REPORT["introspection"]["default_request_fields"][field] = {"type": repr(type(value)), "value": repr(value)[:200]}
        except Exception as exc:
            REPORT["introspection"]["default_request_fields"][field] = {"error": repr(exc)}
    # One synchronous PUT to learn whether CallRESTPut blocks and what it returns.
    started = time.time()
    try:
        reply = rest_api.CallRESTPut(make_request("PUT", BASE + "/result"), json.dumps({"probe": "put"}))
        REPORT["put"] = {"blocked_s": round(time.time() - started, 3), "reply": repr(reply)[:300]}
    except Exception:
        REPORT["put"] = {"error": traceback.format_exc()[-1500:]}
    save()
    issue(1)
except Exception:
    REPORT["errors"].append({"fatal": traceback.format_exc()[-2000:]})
    save()
