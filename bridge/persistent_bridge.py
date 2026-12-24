"""Persistent MainThread bridge for Marvelous Designer's embedded Python (macOS).

Started once per MD session through the plug-in entry bridge/launch.py (a user
click, or md-helper start-persistent pressing the same entry), it installs a repeating
CoreFoundation timer on MD's main run loop and returns at once. The timer
serves broker requests from the unchanged inbox/outbox protocol through
dispatcher.main() on the MainThread.

Why a run-loop timer instead of a loop that pumps Qt events: a script started
from a menu action used to keep MD's main thread for the whole session. When
that start happened while the native menu was still tracking (Accessibility
picks, sometimes real clicks), the menu bar stayed captured: ESC did nothing
and no menu could be opened. Now the plug-in action returns immediately, and
requests run only while the run loop is in its default mode. During menu
tracking, window drags and modal dialogs the timer merely publishes
`paused`, so nothing ever executes nested inside a menu or a modal session.

Liveness is published in runtime/persistent-bridge.json (`serving`, `busy`,
`paused`, `stopped`). Stop: run the plug-in entry again, create
runtime/persistent-bridge.stop (md_bridge_stop), or quit MD. No network
listener and no request-supplied code: requests still go through the
dispatcher's fixed allowlist, schema validation, hash and journal checks.
"""
from __future__ import annotations

import atexit
import builtins
import contextlib
import ctypes
import io
import json
import os
from pathlib import Path
import re
import runpy
import threading
import time
import traceback

PROTOCOL = "1"
# builtins slot holding the live controller; survives between script runs because MD
# keeps one interpreter for the whole session.
CONTROLLER_KEY = "_MARVELOUS_MCP_BRIDGE"
# Retired controllers stay referenced: their ctypes thunk may still be on the stack.
RETIRED_KEY = "_MARVELOUS_MCP_BRIDGE_RETIRED"
# Flags of the earlier Qt-pump loop (until 2026-10-06); used only to hand over to the timer.
LEGACY_ACTIVE_FLAG = "_MARVELOUS_MCP_PERSISTENT"
LEGACY_STOP_FLAG = "_MARVELOUS_MCP_PERSISTENT_STOP"
CORE_FOUNDATION = "/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation"
TICK_S = 0.02
# Agents and recipes send the next command within a moment of the previous result: for this long
# after serving, the timer fires every HOT_TICK_S instead of TICK_S (pickup ~2.5 ms instead of ~10 ms
# on average); idle MD keeps the 20 ms tick.
HOT_WINDOW_S = 2.0
HOT_TICK_S = 0.005
MAX_REQUEST_BYTES = 1024 * 1024
LOG_LIMIT = 1024 * 1024
OP_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
ARGUMENTS_HASH = re.compile(r"^[a-f0-9]{64}$")
# Written by md-helper start-persistent right before it presses the plug-in entry.
AUTOSTART_MARKER = "persistent-autostart.json"


class PersistentBridge:
    """Request serving logic, driven by one tick per timer fire (injectable for tests)."""

    def __init__(self, root, dispatch_main=None, clock=time.time, heartbeat_every=0.5, version=None):
        self.root = Path(root).resolve()
        self.runtime = self.root / "runtime"
        self.inbox = self.runtime / "inbox" / "request.json"
        self.claim = self.runtime / "inbox" / "persistent-claim.json"
        self.heartbeat_path = self.runtime / "persistent-bridge.json"
        self.stop_path = self.runtime / "persistent-bridge.stop"
        self.log_path = self.runtime / "persistent-bridge.log"
        self.dispatch_main = dispatch_main or self.load_dispatcher_main
        self.clock = clock
        self.heartbeat_every = heartbeat_every
        self.version = version
        self.started_at = clock()
        self.last_heartbeat = 0.0
        self.last_state = None
        self.last_request = None
        self.one_shot = None
        self.force_heartbeat_until = 0.0
        self.in_dispatch = False
        self.served = 0
        self.served_at = None
        self.errors = 0
        self.stop_reason = None
        self.loaded_main = None
        self.dispatcher_sources = {}
        self.dispatcher_mtime = None

    # Dispatcher loading: reload only when the file changed; keep the last good module.
    def load_dispatcher_main(self):
        path = self.root / "bridge" / "dispatcher.py"
        sources = {item: item.stat().st_mtime_ns for item in (path.parent / "ext").glob("*.py")
                   if not item.name.startswith("_")}
        sources[path] = path.stat().st_mtime_ns
        if sources != self.dispatcher_sources:
            try:
                # A timestamp-based .pyc can match a same-size edit within one second.
                # Read the fixed source path directly, including on the first load.
                main = runpy.run_path(str(path), run_name="marvelous_mcp_dispatcher")["main"]
                if not callable(main):
                    raise TypeError("Dispatcher main must be callable")
                self.loaded_main, self.dispatcher_sources = main, sources
                self.dispatcher_mtime = max(sources.values())
                self.log("dispatcher loaded", mtime=self.dispatcher_mtime)
            except Exception:
                if self.loaded_main is None:
                    raise
                self.log("dispatcher reload failed; keeping previous module", error=traceback.format_exc()[-1500:])
        return self.loaded_main()

    def log(self, message, **details):
        try:
            self.runtime.mkdir(parents=True, exist_ok=True, mode=0o700)
            if self.log_path.exists() and self.log_path.stat().st_size > LOG_LIMIT:
                os.replace(self.log_path, self.log_path.with_suffix(".log.1"))
            with self.log_path.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps({"t": round(self.clock(), 3), "message": message, **details}, default=repr) + "\n")
        except OSError:
            pass

    def write_heartbeat(self, state, **extra):
        payload = {"schema_version": PROTOCOL, "state": state, "pid": os.getpid(), "driver": "runloop-timer",
                   "started_at": self.started_at, "heartbeat_at": self.clock(), "served": self.served,
                   "errors": self.errors, "md_version": self.version, "dispatcher_mtime": self.dispatcher_mtime, **extra}
        self.runtime.mkdir(parents=True, exist_ok=True, mode=0o700)
        temp = self.heartbeat_path.with_name(".persistent-bridge.%d.tmp" % os.getpid())
        with temp.open("w", encoding="utf-8") as stream:
            json.dump(payload, stream, sort_keys=True, default=repr)
        os.chmod(temp, 0o600)
        os.replace(temp, self.heartbeat_path)
        self.last_heartbeat, self.last_state = payload["heartbeat_at"], state

    def heartbeat_due(self, state, now):
        return state != self.last_state or now - self.last_heartbeat >= self.heartbeat_every or now < self.force_heartbeat_until

    def pending_request(self):
        """Return (identity, request) for a new, plausible, claimed inbox request, else None."""
        try:
            info = self.inbox.lstat()
        except FileNotFoundError:
            return None
        if not self.inbox.is_file() or self.inbox.is_symlink() or info.st_size > MAX_REQUEST_BYTES:
            return None
        if self.last_request is not None and self.last_request[2] == info.st_mtime_ns:
            return None  # Unchanged file: skip the read on every idle tick.
        try:
            request = json.loads(self.inbox.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None  # Broker writes atomically; a transient read failure retries next tick.
        if not isinstance(request, dict):
            return None
        identity = (request.get("operation_id"), request.get("arguments_hash"), info.st_mtime_ns)
        if identity == self.last_request:
            return None
        if self.one_shot is not None and identity[0] == self.one_shot:
            # Helper-path request handed over by the plug-in click (no claim by design).
            self.one_shot = None
            if unclaimed_pending(self.root, self.clock) == identity[0]:
                return identity, request
        # Explicit handoff: the broker writes this claim only when it chose this bridge
        # instead of the Accessibility helper. Without it the request belongs to the
        # one-shot path (or was abandoned there) and must never be executed here.
        try:
            claim = json.loads(self.claim.read_text(encoding="utf-8")) if not self.claim.is_symlink() else None
        except (OSError, ValueError):
            claim = None
        if not isinstance(claim, dict) or claim.get("operation_id") != identity[0] or claim.get("arguments_hash") != identity[1]:
            return None
        if self.answered(identity):
            # The last request of an earlier bridge run stays in the inbox; serving it again on
            # every start only replayed the dispatcher journal and rewrote the same result.
            self.last_request = identity
            return None
        # An expired claimed request still goes to the dispatcher: it refuses it before any
        # native call and writes an attributed `expired` failure, so the broker never waits
        # for a result that would not come.
        return identity, request

    def answered(self, identity):
        operation_id, arguments_hash = identity[0], identity[1]
        if not isinstance(operation_id, str) or not OP_ID.fullmatch(operation_id):
            return False
        outbox = self.runtime / "outbox" / (operation_id + ".json")
        try:
            if outbox.is_symlink() or not outbox.is_file() or outbox.stat().st_size > MAX_REQUEST_BYTES * 4:
                return False
            result = json.loads(outbox.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return False
        return isinstance(result, dict) and result.get("arguments_hash") == arguments_hash

    def refuse_unserved(self, identity, code, message):
        """Answer a claimed request that never reached a native call with an attributed failure.

        Without it the broker waits out the whole timeout and records `unknown`, which blocks every
        mutation until md_job_resolve. Written only while neither a result nor the dispatcher journal
        (created exclusively before the first native mutation) exists, so it can never mask an outcome.
        """
        operation_id, arguments_hash = identity[0], identity[1]
        if not isinstance(operation_id, str) or not OP_ID.fullmatch(operation_id):
            return False
        if not isinstance(arguments_hash, str) or not ARGUMENTS_HASH.fullmatch(arguments_hash):
            return False
        outbox = self.runtime / "outbox" / (operation_id + ".json")
        journal = self.runtime / "dispatcher-journal" / (operation_id + ".json")
        if any(path.exists() or path.is_symlink() for path in (outbox, journal)):
            return False
        failure = {"schema_version": PROTOCOL, "operation_id": operation_id, "arguments_hash": arguments_hash, "status": "failed",
                   "error": {"code": code, "message": message, "details": {"native_execution": "none", "stage": "bridge"}},
                   "verification": {"level": "not_verified", "checks": []}, "completed_at": self.clock()}
        # Staged beside outbox/ (same volume): the broker watches outbox/ and reacts to the rename.
        staging = self.runtime / "outbox-tmp"
        staging.mkdir(parents=True, exist_ok=True, mode=0o700)
        outbox.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        temp = staging / (".refusal-%s.%d.tmp" % (operation_id, os.getpid()))
        with temp.open("w", encoding="utf-8") as stream:
            json.dump(failure, stream, sort_keys=True)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temp, 0o600)
        os.replace(temp, outbox)
        self.log("refused without native execution", operation_id=operation_id, code=code)
        return True

    def serve(self, identity, request):
        self.last_request = identity
        self.write_heartbeat("busy", operation_id=identity[0], busy_until=request.get("expires_at"))
        started = self.clock()
        captured = io.StringIO()
        self.in_dispatch = True
        try:
            # Never write to MD's console streams from a timer callout.
            with contextlib.redirect_stdout(captured), contextlib.redirect_stderr(captured):
                response = self.dispatch_main() or {}
            status = response.get("status") if isinstance(response, dict) else None
        except Exception:
            self.errors += 1
            status = "bridge_exception"
            error = traceback.format_exc()[-2000:]
            self.log("dispatch raised", operation_id=identity[0], error=error)
            # Typically the dispatcher (or an extension) failed to load: nothing ran natively.
            last = error.strip().splitlines()[-1][:300] if error.strip() else "unknown error"
            try:
                if self.refuse_unserved(identity, "bridge_dispatch_failed", "The MD bridge could not run the dispatcher (" + last
                                        + "); nothing ran. Fix the adapter (runtime/persistent-bridge.log), then retry with the same operation_id."):
                    status = "refused_not_executed"
            except OSError:
                pass
        finally:
            self.in_dispatch = False
        self.served += 1
        self.served_at = self.clock()
        output = captured.getvalue().strip()
        self.log("served", operation_id=identity[0], status=status, seconds=round(self.clock() - started, 3),
                 **({"output": output[-500:]} if output else {}))
        self.write_heartbeat("serving")

    def tick(self, default_mode=True, mode=None):
        """One timer fire. Returns False once the bridge must stop."""
        if self.stop_reason is not None:
            return False
        if self.in_dispatch:
            return True  # A native call pumped the run loop; never nest requests.
        now = self.clock()
        if self.stop_path.exists():
            self.stop("stop_file")
            return False
        if not default_mode:
            # Menu tracking, window drag or modal dialog: report, never execute.
            if self.heartbeat_due("paused", now):
                self.write_heartbeat("paused", ui_mode=mode)
            return True
        pending = self.pending_request()
        if pending is not None:
            self.serve(*pending)
        elif self.heartbeat_due("serving", now):
            self.write_heartbeat("serving")
        return True

    def start(self, one_shot=None):
        if self.stop_path.exists():
            self.stop_path.unlink()
        self.one_shot = one_shot
        self.write_heartbeat("serving")
        self.log("persistent bridge started", root=str(self.root), driver="runloop-timer",
                 **({"one_shot": one_shot} if one_shot else {}))

    def stop(self, reason):
        if self.stop_reason is not None:
            return
        # A request the broker already claimed for this bridge would otherwise wait out its timeout.
        try:
            pending = self.pending_request()
            if pending is not None:
                self.refuse_unserved(pending[0], "bridge_stopped", "The MD bridge stopped (" + reason + ") before running this request; "
                                     "nothing ran. Start it with md_bridge_start, then retry with the same operation_id.")
        except Exception:  # noqa: BLE001 - stopping must always succeed
            self.log("refusing the pending request on stop failed", error=traceback.format_exc()[-800:])
        self.stop_reason = reason
        try:
            self.write_heartbeat("stopped", stop_reason=reason)
        except OSError:
            pass
        if self.stop_path.exists():
            try:
                self.stop_path.unlink()
            except OSError:
                pass
        self.log("persistent bridge stopped", reason=reason, served=self.served)


class RunLoopTimer:
    """Repeating CFRunLoopTimer on the main run loop in all common modes.

    `fire(default_mode, mode_name)` runs on the MainThread. Common modes keep the
    heartbeat alive during menu tracking and modal sessions; the callee decides
    from `default_mode` whether it may execute anything.
    """

    CALLBACK = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_void_p)

    def __init__(self, interval, fire, on_error):
        cf = ctypes.CDLL(CORE_FOUNDATION)
        cf.CFAbsoluteTimeGetCurrent.restype = ctypes.c_double
        cf.CFRunLoopGetMain.restype = ctypes.c_void_p
        cf.CFRunLoopGetCurrent.restype = ctypes.c_void_p
        cf.CFRunLoopTimerCreate.restype = ctypes.c_void_p
        cf.CFRunLoopTimerCreate.argtypes = [ctypes.c_void_p, ctypes.c_double, ctypes.c_double, ctypes.c_ulong,
                                            ctypes.c_long, self.CALLBACK, ctypes.c_void_p]
        cf.CFRunLoopTimerSetTolerance.argtypes = [ctypes.c_void_p, ctypes.c_double]
        cf.CFRunLoopAddTimer.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
        cf.CFRunLoopTimerInvalidate.argtypes = [ctypes.c_void_p]
        cf.CFRunLoopTimerSetNextFireDate.argtypes = [ctypes.c_void_p, ctypes.c_double]
        cf.CFRelease.argtypes = [ctypes.c_void_p]
        cf.CFRunLoopCopyCurrentMode.restype = ctypes.c_void_p
        cf.CFRunLoopCopyCurrentMode.argtypes = [ctypes.c_void_p]
        cf.CFEqual.restype = ctypes.c_ubyte
        cf.CFEqual.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        cf.CFStringGetCString.restype = ctypes.c_ubyte
        cf.CFStringGetCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_long, ctypes.c_uint32]
        self.cf = cf
        self.default_mode = ctypes.c_void_p.in_dll(cf, "kCFRunLoopDefaultMode").value
        common_modes = ctypes.c_void_p.in_dll(cf, "kCFRunLoopCommonModes").value
        self.fire, self.on_error = fire, on_error
        self.thunk = self.CALLBACK(self._callout)  # must outlive the timer
        self.timer = cf.CFRunLoopTimerCreate(None, cf.CFAbsoluteTimeGetCurrent() + interval, interval, 0, 0, self.thunk, None)
        if not self.timer:
            raise OSError("CFRunLoopTimerCreate failed")
        cf.CFRunLoopTimerSetTolerance(self.timer, interval / 4)
        cf.CFRunLoopAddTimer(cf.CFRunLoopGetMain(), self.timer, common_modes)

    def mode(self):
        mode = self.cf.CFRunLoopCopyCurrentMode(self.cf.CFRunLoopGetCurrent())
        if not mode:
            return False, None
        try:
            buffer = ctypes.create_string_buffer(128)
            name = buffer.value.decode("utf-8", "replace") if self.cf.CFStringGetCString(mode, buffer, 128, 0x08000100) else None
            return bool(self.cf.CFEqual(mode, self.default_mode)), name
        finally:
            self.cf.CFRelease(mode)

    def _callout(self, _timer, _info):
        try:
            self.fire(*self.mode())
        except BaseException:  # noqa: BLE001 - nothing may propagate into CoreFoundation
            self.on_error(traceback.format_exc()[-2000:])

    def fire_soon(self, delay):
        """Bring the next fire forward (the repeating interval stays unchanged)."""
        if self.timer:
            self.cf.CFRunLoopTimerSetNextFireDate(self.timer, self.cf.CFAbsoluteTimeGetCurrent() + delay)

    def invalidate(self):
        if self.timer:
            timer, self.timer = self.timer, None
            self.cf.CFRunLoopTimerInvalidate(timer)
            self.cf.CFRelease(timer)


class AppNapGuard:
    """Holds an NSProcessInfo user-initiated activity while the bridge serves.

    macOS App Nap throttles the timers of an occluded app to seconds, so an agent
    request would wait until MD comes to the front. The activity keeps MD awake
    for the bridge only; idle system sleep stays allowed. Ended on stop.
    """

    # NSActivityUserInitiatedAllowingIdleSystemSleep = NSActivityUserInitiated & ~NSActivityIdleSystemSleepDisabled
    OPTIONS = 0x00FFFFFF & ~(1 << 20)

    def __init__(self, reason="Marvelous MCP bridge serves agent requests"):
        objc = ctypes.cdll.LoadLibrary("/usr/lib/libobjc.A.dylib")
        objc.objc_getClass.restype = ctypes.c_void_p
        objc.objc_getClass.argtypes = [ctypes.c_char_p]
        objc.sel_registerName.restype = ctypes.c_void_p
        objc.sel_registerName.argtypes = [ctypes.c_char_p]
        send = lambda restype, *argtypes: ctypes.CFUNCTYPE(restype, ctypes.c_void_p, ctypes.c_void_p, *argtypes)(("objc_msgSend", objc))
        self.objc, self.send_id, self.send_str = objc, send(ctypes.c_void_p), send(ctypes.c_void_p, ctypes.c_char_p)
        self.send_begin = send(ctypes.c_void_p, ctypes.c_uint64, ctypes.c_void_p)
        self.send_void, self.send_plain = send(None, ctypes.c_void_p), send(None)
        self.info = self.send_id(objc.objc_getClass(b"NSProcessInfo"), self.sel("processInfo"))
        text = self.send_str(objc.objc_getClass(b"NSString"), self.sel("stringWithUTF8String:"), reason.encode())
        token = self.send_begin(self.info, self.sel("beginActivityWithOptions:reason:"), self.OPTIONS, text) if self.info and text else None
        # The returned activity is autoreleased: retain it for the bridge's lifetime.
        self.token = self.send_id(token, self.sel("retain")) if token else None

    def sel(self, name):
        return self.objc.sel_registerName(name.encode())

    def end(self):
        if self.token:
            token, self.token = self.token, None
            self.send_void(self.info, self.sel("endActivity:"), token)
            self.send_plain(token, self.sel("release"))


class Controller:
    """Owns one bridge, its timer and its App Nap guard; stored in builtins while serving."""

    def __init__(self, bridge, interval=TICK_S, timer_factory=RunLoopTimer, nap_guard_factory=AppNapGuard):
        self.bridge = bridge
        self.timer = timer_factory(interval, self.fire, lambda error: bridge.log("timer callout raised", error=error))
        try:
            self.nap_guard = nap_guard_factory() if nap_guard_factory else None
        except (OSError, AttributeError, ValueError):
            self.nap_guard = None
            bridge.log("App Nap guard unavailable; requests may wait while MD is occluded", error=traceback.format_exc()[-800:])

    def running(self):
        return self.bridge.stop_reason is None and self.timer is not None and bool(self.timer.timer)

    def fire(self, default_mode, mode):
        try:
            keep = self.bridge.tick(default_mode, mode)
        except Exception:
            self.bridge.errors += 1
            self.bridge.log("tick raised", error=traceback.format_exc()[-2000:])
            keep = True
        if not keep:
            self.retire()
            return
        served_at = self.bridge.served_at
        if served_at is not None and self.bridge.clock() - served_at < HOT_WINDOW_S and hasattr(self.timer, "fire_soon"):
            self.timer.fire_soon(HOT_TICK_S)

    def stop(self, reason):
        self.bridge.stop(reason)
        self.retire()

    def retire(self):
        self.timer.invalidate()
        if self.nap_guard is not None:
            self.nap_guard.end()
        retired = getattr(builtins, RETIRED_KEY, None)
        if not isinstance(retired, list):
            retired = []
            setattr(builtins, RETIRED_KEY, retired)
        if self not in retired:
            retired.append(self)
        if getattr(builtins, CONTROLLER_KEY, None) is self:
            setattr(builtins, CONTROLLER_KEY, None)


def unclaimed_pending(root, clock=time.time):
    """Operation ID of an inbox request the one-shot path still owes an answer, else None.

    Used by the registered plug-in entry: when the helper (or the user) triggers it
    for a request that was not handed to the bridge, that request is answered once
    on the bridge's first default-mode tick, outside the menu action.
    """
    root = Path(root)
    inbox = root / "runtime" / "inbox" / "request.json"
    try:
        if inbox.is_symlink() or not inbox.is_file() or inbox.stat().st_size > MAX_REQUEST_BYTES:
            return None
        request = json.loads(inbox.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    operation_id = request.get("operation_id") if isinstance(request, dict) else None
    if not isinstance(operation_id, str) or not OP_ID.fullmatch(operation_id):
        return None
    expires = request.get("expires_at")
    if not isinstance(expires, (int, float)) or isinstance(expires, bool) or expires < clock():
        return None
    if (root / "runtime" / "outbox" / (operation_id + ".json")).exists():
        return None
    claim_path = root / "runtime" / "inbox" / "persistent-claim.json"
    try:
        claim = json.loads(claim_path.read_text(encoding="utf-8")) if not claim_path.is_symlink() else None
    except (OSError, ValueError):
        claim = None
    if isinstance(claim, dict) and claim.get("operation_id") == operation_id:
        return None  # handed to the bridge by the broker, not to this one-shot run
    return operation_id


def consume_autostart_marker(root, clock=time.time, pid=None):
    """True when md-helper's start-only marker for this MD process is fresh. Removes it.

    The plug-in entry toggles the bridge. md-helper start-persistent presses that entry without
    user interaction and writes this marker first, so its press can only start the bridge and
    never stops one that is already serving. Stale or foreign markers are removed and ignored.
    """
    path = Path(root) / "runtime" / AUTOSTART_MARKER
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 4096:
            return False
        marker = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    finally:
        with contextlib.suppress(OSError):
            if path.exists() or path.is_symlink():
                path.unlink()
    if not isinstance(marker, dict) or marker.get("schema_version") != PROTOCOL:
        return False
    expires = marker.get("expires_at")
    if isinstance(expires, bool) or not isinstance(expires, (int, float)) or expires < clock():
        return False
    return marker.get("pid") == (os.getpid() if pid is None else pid)


def md_version():
    try:
        import utility_api
        return [utility_api.GetMajorVersion(), utility_api.GetMinorVersion(), utility_api.GetPatchVersion()]
    except Exception:
        return None


def main(timer_factory=RunLoopTimer):
    root = Path(globals().get("__file__") or "").resolve().parent.parent
    plugin = bool(globals().get("MARVELOUS_MCP_PLUGIN"))
    if not (root / "bridge" / "dispatcher.py").is_file():
        print("Marvelous MCP bridge: start it through bridge/launch.py")
        return "unknown_root"
    autostart = bool(globals().get("MARVELOUS_MCP_AUTOSTART")) or (plugin and consume_autostart_marker(root))
    active = getattr(builtins, CONTROLLER_KEY, None)
    if active is not None and active.running():
        if autostart:
            print("Marvelous MCP bridge: already serving")
            return "already_running"
        pending = unclaimed_pending(root) if plugin else None
        if pending:
            # A helper-triggered click for a request that was not handed to the bridge,
            # not the user's stop toggle: answer it on the next default-mode tick.
            active.bridge.one_shot = pending
            return "one_shot_queued"
        active.stop("plugin_toggle")
        print("Marvelous MCP bridge: stopped (%d requests); run the plug-in again to start it" % active.bridge.served)
        return "stopped"
    if threading.current_thread() is not threading.main_thread():
        print("Marvelous MCP bridge: must run on MD's MainThread")
        return "wrong_thread"
    bridge = PersistentBridge(root, version=md_version())
    if getattr(builtins, LEGACY_ACTIVE_FLAG, False):
        # The earlier pump loop is on the stack below this plug-in run: it ends at its next
        # step; republish the heartbeat for a moment so its final "stopped" is replaced.
        setattr(builtins, LEGACY_STOP_FLAG, True)
        bridge.force_heartbeat_until = bridge.clock() + 3.0
    try:
        controller = Controller(bridge, timer_factory=timer_factory)
    except (OSError, AttributeError, ValueError) as error:
        print("Marvelous MCP bridge: CoreFoundation run-loop timer unavailable (%s); not started" % error)
        return "unsupported_runloop"
    bridge.start(one_shot=unclaimed_pending(root) if plugin else None)
    setattr(builtins, CONTROLLER_KEY, controller)
    # An interpreter shutdown must never leave a timer that calls into a finalized Python.
    atexit.register(controller.stop, "interpreter_exit")
    print("Marvelous MCP bridge: serving; MD stays fully usable. Run the plug-in again to stop.")
    return "serving"


if __name__ == "__main__":
    main()
