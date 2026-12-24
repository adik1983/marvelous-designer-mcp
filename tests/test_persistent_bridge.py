"""Offline contract tests for the persistent run-loop bridge.

Fakes replace the clock, the timer and dispatcher.main(); they verify tick,
heartbeat, dedupe, pause and stop semantics. One test drives a real
CoreFoundation timer in this process (macOS only) to check the ctypes binding
and the default-mode detection; none of this exercises Marvelous Designer.
"""
import builtins
import ctypes
import importlib.util
import json
import os
import shutil
from pathlib import Path
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("md_persistent_bridge", ROOT / "bridge/persistent_bridge.py")
persistent = importlib.util.module_from_spec(spec)
spec.loader.exec_module(persistent)


class Clock:
    def __init__(self, start=1000.0, step=0.01):
        self.now, self.step = start, step

    def __call__(self):
        self.now += self.step
        return self.now


class FakeTimer:
    def __init__(self, interval, fire, on_error):
        self.interval, self.fire, self.on_error = interval, fire, on_error
        self.timer = object()
        self.invalidated = 0
        self.soon = []

    def fire_soon(self, delay):
        self.soon.append(delay)

    def invalidate(self):
        self.invalidated += 1
        self.timer = None


class Harness:
    def __init__(self, root, **options):
        self.root = Path(root)
        (self.root / "runtime" / "inbox").mkdir(parents=True, exist_ok=True)
        (self.root / "runtime" / "outbox").mkdir(parents=True, exist_ok=True)
        self.clock = Clock()
        self.dispatched = []
        self.raise_next = False
        self.print_next = None
        self.bridge = persistent.PersistentBridge(self.root, dispatch_main=self.dispatch, clock=self.clock, **options)

    def dispatch(self):
        request = json.loads((self.root / "runtime/inbox/request.json").read_text())
        if self.raise_next:
            self.raise_next = False
            raise RuntimeError("native boom")
        if self.print_next:
            print(self.print_next)
        self.dispatched.append(request["operation_id"])
        heartbeat = self.heartbeat()
        assert heartbeat["state"] == "busy" and heartbeat["operation_id"] == request["operation_id"]
        response = {"operation_id": request["operation_id"], "status": "succeeded"}
        (self.root / "runtime/outbox" / (request["operation_id"] + ".json")).write_text(json.dumps(response))
        return response

    def request(self, operation_id, expires_in=60, arguments_hash="h", claim=True):
        path = self.root / "runtime/inbox/request.json"
        temp = path.with_suffix(".tmp")
        temp.write_text(json.dumps({"operation_id": operation_id, "arguments_hash": arguments_hash,
                                    "expires_at": self.clock.now + expires_in}))
        temp.replace(path)
        claim_path = self.root / "runtime/inbox/persistent-claim.json"
        if claim:
            claim_path.write_text(json.dumps({"operation_id": operation_id, "arguments_hash": arguments_hash}))
        elif claim_path.exists():
            claim_path.unlink()

    def heartbeat(self):
        return json.loads((self.root / "runtime/persistent-bridge.json").read_text())


class PersistentBridgeTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        for key in (persistent.CONTROLLER_KEY, persistent.LEGACY_ACTIVE_FLAG, persistent.LEGACY_STOP_FLAG):
            if hasattr(builtins, key):
                delattr(builtins, key)

    def test_serves_each_claimed_request_once_and_publishes_heartbeat(self):
        h = Harness(self.temp.name)
        h.bridge.start()
        h.request("op-1")
        for _ in range(5):
            self.assertTrue(h.bridge.tick())
        self.assertEqual(h.dispatched, ["op-1"])
        self.assertEqual(h.heartbeat()["state"], "serving")
        self.assertEqual(h.heartbeat()["served"], 1)
        self.assertEqual(h.heartbeat()["driver"], "runloop-timer")
        h.request("op-2")
        h.bridge.tick()
        self.assertEqual(h.dispatched, ["op-1", "op-2"])

    def test_rewritten_identical_request_is_served_again_only_when_file_changes(self):
        h = Harness(self.temp.name)
        h.request("op-1")
        h.bridge.tick()
        h.bridge.tick()
        self.assertEqual(h.dispatched, ["op-1"])
        time.sleep(0.01)
        h.request("op-1")  # broker retry with identical id: dispatcher journal dedupes natively
        h.bridge.tick()
        self.assertEqual(h.dispatched, ["op-1", "op-1"])

    def test_request_without_matching_claim_belongs_to_helper_path(self):
        h = Harness(self.temp.name)
        h.request("helper-owned", claim=False)
        h.bridge.tick()
        self.assertEqual(h.dispatched, [])
        h.request("op-2")
        (h.root / "runtime/inbox/persistent-claim.json").write_text(json.dumps({"operation_id": "op-2", "arguments_hash": "other"}))
        h.bridge.tick()
        self.assertEqual(h.dispatched, [])
        h.request("op-3")
        h.bridge.tick()
        self.assertEqual(h.dispatched, ["op-3"])

    def test_claim_written_after_the_request_is_picked_up(self):
        h = Harness(self.temp.name)
        h.request("op-1", claim=False)
        h.bridge.tick()
        (h.root / "runtime/inbox/persistent-claim.json").write_text(json.dumps({"operation_id": "op-1", "arguments_hash": "h"}))
        h.bridge.tick()
        self.assertEqual(h.dispatched, ["op-1"])

    def test_expired_claimed_request_goes_to_the_dispatcher_which_refuses_it(self):
        # dispatcher.main() checks expiry before any native call and writes an attributed failure.
        h = Harness(self.temp.name)
        h.request("late", expires_in=-5)
        h.bridge.tick()
        self.assertEqual(h.dispatched, ["late"])
        h.bridge.tick()
        self.assertEqual(h.dispatched, ["late"])

    def test_answered_claimed_request_is_not_served_again_by_a_new_bridge(self):
        h = Harness(self.temp.name)
        h.request("done")
        (h.root / "runtime/outbox/done.json").write_text(json.dumps({"operation_id": "done", "arguments_hash": "h", "status": "succeeded"}))
        h.bridge.start()
        h.bridge.tick()
        h.bridge.tick()
        self.assertEqual(h.dispatched, [])
        # A result for different arguments does not count as answered.
        h.request("done", arguments_hash="other")
        (h.root / "runtime/inbox/persistent-claim.json").write_text(json.dumps({"operation_id": "done", "arguments_hash": "other"}))
        h.bridge.tick()
        self.assertEqual(h.dispatched, ["done"])

    def test_invalid_or_partial_inbox_is_ignored(self):
        h = Harness(self.temp.name)
        (h.root / "runtime/inbox/request.json").write_text("{not json")
        self.assertTrue(h.bridge.tick())
        (h.root / "runtime/inbox/request.json").write_text("[1,2]")
        self.assertTrue(h.bridge.tick())
        self.assertEqual(h.dispatched, [])

    def test_dispatch_exception_keeps_bridge_alive(self):
        h = Harness(self.temp.name)
        h.raise_next = True
        h.request("op-1")
        self.assertTrue(h.bridge.tick())
        self.assertEqual(h.bridge.errors, 1)
        self.assertFalse(h.bridge.in_dispatch)
        h.request("op-2")
        self.assertTrue(h.bridge.tick())
        self.assertEqual(h.dispatched, ["op-2"])
        self.assertIn("native boom", (h.root / "runtime/persistent-bridge.log").read_text())

    def test_dispatcher_that_cannot_load_refuses_the_claimed_request_without_native_execution(self):
        h = Harness(self.temp.name)
        (h.root / "bridge").mkdir()
        (h.root / "bridge/dispatcher.py").write_text("def main(:\n")  # broken from the first load on
        h.bridge = persistent.PersistentBridge(h.root, clock=h.clock)
        digest = "a" * 64
        h.request("op-broken", arguments_hash=digest)
        self.assertTrue(h.bridge.tick())
        result = json.loads((h.root / "runtime/outbox/op-broken.json").read_text())
        self.assertEqual((result["status"], result["error"]["code"]), ("failed", "bridge_dispatch_failed"))
        self.assertEqual(result["error"]["details"]["native_execution"], "none")
        self.assertEqual((result["operation_id"], result["arguments_hash"]), ("op-broken", digest))
        self.assertIn("SyntaxError", result["error"]["message"])
        self.assertEqual([p.name for p in (h.root / "runtime/outbox").iterdir() if p.suffix == ".tmp"], [])
        # A step whose dispatcher journal exists may have reached MD: never answered as not executed.
        (h.root / "runtime/dispatcher-journal").mkdir(parents=True)
        (h.root / "runtime/dispatcher-journal/op-started.json").write_text("{}")
        h.request("op-started", arguments_hash=digest)
        self.assertTrue(h.bridge.tick())
        self.assertFalse((h.root / "runtime/outbox/op-started.json").exists())

    def test_stopping_with_a_claimed_unserved_request_refuses_it_without_native_execution(self):
        h = Harness(self.temp.name)
        h.bridge.start()
        digest = "b" * 64
        h.request("op-claimed", arguments_hash=digest)
        (h.root / "runtime/persistent-bridge.stop").write_text("")
        self.assertFalse(h.bridge.tick())
        self.assertEqual(h.dispatched, [])
        result = json.loads((h.root / "runtime/outbox/op-claimed.json").read_text())
        self.assertEqual((result["status"], result["error"]["code"]), ("failed", "bridge_stopped"))
        self.assertEqual(result["error"]["details"]["native_execution"], "none")
        # A request the broker did not claim for this bridge is not answered.
        other = Harness(tempfile.mkdtemp(dir=self.temp.name))
        other.bridge.start()
        other.request("op-unclaimed", arguments_hash=digest, claim=False)
        other.bridge.stop("plugin_toggle")
        self.assertFalse((other.root / "runtime/outbox/op-unclaimed.json").exists())

    def test_menu_or_modal_mode_pauses_without_executing(self):
        h = Harness(self.temp.name)
        h.request("op-1")
        for _ in range(3):
            self.assertTrue(h.bridge.tick(False, "NSEventTrackingRunLoopMode"))
        self.assertEqual(h.dispatched, [])
        self.assertEqual(h.heartbeat()["state"], "paused")
        self.assertEqual(h.heartbeat()["ui_mode"], "NSEventTrackingRunLoopMode")
        h.bridge.tick(True, "kCFRunLoopDefaultMode")
        self.assertEqual(h.dispatched, ["op-1"])
        self.assertEqual(h.heartbeat()["state"], "serving")

    def test_heartbeat_is_rate_limited_but_follows_state_changes(self):
        h = Harness(self.temp.name, heartbeat_every=0.5)
        h.clock.step = 0.02
        h.bridge.start()
        first = h.heartbeat()["heartbeat_at"]
        h.bridge.tick()
        self.assertEqual(h.heartbeat()["heartbeat_at"], first)
        h.bridge.tick(False, "NSModalPanelRunLoopMode")
        self.assertEqual(h.heartbeat()["state"], "paused")
        h.clock.now += 1
        h.bridge.tick()
        self.assertGreater(h.heartbeat()["heartbeat_at"], first)

    def test_no_nested_request_while_a_native_call_pumps_the_run_loop(self):
        h = Harness(self.temp.name)
        nested = []

        def dispatch():
            nested.append(h.bridge.tick())
            return h.dispatch()
        h.bridge.dispatch_main = dispatch
        h.request("op-1")
        h.bridge.tick()
        self.assertEqual(nested, [True])
        self.assertEqual(h.dispatched, ["op-1"])

    def test_dispatcher_output_never_reaches_the_console(self):
        h = Harness(self.temp.name)
        h.print_next = "Marvelous MCP bridge: op-1 succeeded"
        h.request("op-1")
        stdout = sys.stdout
        h.bridge.tick()
        self.assertIs(sys.stdout, stdout)
        self.assertIn("op-1 succeeded", (h.root / "runtime/persistent-bridge.log").read_text())

    def test_stop_file_ends_bridge_and_marks_heartbeat_stopped(self):
        h = Harness(self.temp.name)
        (h.root / "runtime/persistent-bridge.stop").write_text("")
        h.bridge.start()  # a stale stop file from an earlier session is cleared
        self.assertTrue(h.bridge.tick())
        (h.root / "runtime/persistent-bridge.stop").write_text("")
        self.assertFalse(h.bridge.tick())
        self.assertEqual(h.heartbeat()["state"], "stopped")
        self.assertEqual(h.heartbeat()["stop_reason"], "stop_file")
        self.assertFalse((h.root / "runtime/persistent-bridge.stop").exists())
        h.request("after-stop")
        self.assertFalse(h.bridge.tick())
        self.assertEqual(h.dispatched, [])

    def test_one_shot_helper_request_runs_on_first_idle_tick_only(self):
        h = Harness(self.temp.name)
        h.request("helper-op", claim=False)
        h.bridge.start(one_shot="helper-op")
        h.bridge.tick(False, "NSEventTrackingRunLoopMode")  # still inside the menu: never
        self.assertEqual(h.dispatched, [])
        h.bridge.tick()
        self.assertEqual(h.dispatched, ["helper-op"])
        self.assertIsNone(h.bridge.one_shot)
        h.request("helper-2", claim=False)
        h.bridge.tick()
        self.assertEqual(h.dispatched, ["helper-op"])

    def test_one_shot_skips_answered_or_expired_requests(self):
        h = Harness(self.temp.name)
        h.request("answered", claim=False)
        (h.root / "runtime/outbox/answered.json").write_text("{}")
        h.bridge.start(one_shot="answered")
        h.bridge.tick()
        self.assertEqual(h.dispatched, [])

    def test_dispatcher_reload_keeps_last_good_module(self):
        root = Path(self.temp.name)
        (root / "bridge").mkdir()
        (root / "runtime").mkdir()
        source = root / "bridge/dispatcher.py"
        source.write_text("def main():\n    return {'status': 'v1'}\n")
        os.utime(source, (1700000000, 1700000000.1))
        bridge = persistent.PersistentBridge(root)
        self.assertEqual(bridge.load_dispatcher_main(), {"status": "v1"})
        source.write_text("def main(:\n")  # syntax error mid-edit
        os.utime(source, (1700000000, 1700000000.2))
        self.assertEqual(bridge.load_dispatcher_main(), {"status": "v1"})
        source.write_text("def main():\n    return {'status': 'v2'}\n")
        os.utime(source, (1700000000, 1700000000.3))
        self.assertEqual(bridge.load_dispatcher_main(), {"status": "v2"})

    def test_same_size_extension_edit_reloads_even_if_dispatcher_has_newer_timestamp(self):
        root = Path(self.temp.name)
        (root / "config").mkdir()
        shutil.copyfile(ROOT / "config/host.json", root / "config/host.json")
        (root / "bridge/ext").mkdir(parents=True)
        source = root / "bridge/dispatcher.py"
        source.write_text((ROOT / "bridge/dispatcher.py").read_text() + "\ndef main(): return Dispatcher.probe()\n")
        os.utime(source, (1700000001, 1700000001))
        ext = root / "bridge/ext/probe.py"
        bridge = persistent.PersistentBridge(root)
        for version in (1, 2):
            ext.write_text(f"HANDLERS = {{}}\nclass Commands:\n    def probe(): return {version}\n")
            os.utime(ext, (1700000000, 1700000000 + version / 10))
            self.assertEqual(bridge.load_dispatcher_main(), version)

    def test_extension_change_reloads_the_dispatcher(self):
        root = Path(self.temp.name)
        (root / "bridge/ext").mkdir(parents=True)
        (root / "runtime").mkdir()
        (root / "bridge/dispatcher.py").write_text("import pathlib\ndef main():\n    return {'ext': (pathlib.Path(__file__).parent / 'ext/x.py').read_text().strip()}\n")
        ext = root / "bridge/ext/x.py"
        ext.write_text("v1\n")
        bridge = persistent.PersistentBridge(root)
        self.assertEqual(bridge.load_dispatcher_main(), {"ext": "v1"})
        first = bridge.dispatcher_mtime
        time.sleep(0.01)
        ext.write_text("v2\n")
        self.assertEqual(bridge.load_dispatcher_main(), {"ext": "v2"})
        self.assertGreater(bridge.dispatcher_mtime, first)

    def _main_root(self):
        root = Path(self.temp.name)
        (root / "bridge").mkdir(exist_ok=True)
        (root / "bridge/dispatcher.py").write_text("def main():\n    return {'status': 'succeeded'}\n")
        (root / "runtime/inbox").mkdir(parents=True, exist_ok=True)
        (root / "runtime/outbox").mkdir(parents=True, exist_ok=True)
        original = persistent.__dict__.get("__file__")
        persistent.__file__ = str(root / "bridge/persistent_bridge.py")
        self.addCleanup(setattr, persistent, "__file__", original)
        return root

    def _inbox(self, root, operation_id="op-1", expires_in=60, claim=False, answered=False):
        inbox = Path(root) / "runtime/inbox"
        inbox.mkdir(parents=True, exist_ok=True)
        (Path(root) / "runtime/outbox").mkdir(parents=True, exist_ok=True)
        (inbox / "request.json").write_text(json.dumps({"operation_id": operation_id, "arguments_hash": "h", "expires_at": time.time() + expires_in}))
        if claim:
            (inbox / "persistent-claim.json").write_text(json.dumps({"operation_id": operation_id, "arguments_hash": "h"}))
        if answered:
            (Path(root) / "runtime/outbox" / (operation_id + ".json")).write_text("{}")

    def test_main_installs_timer_returns_at_once_and_second_run_stops(self):
        self._main_root()
        self.assertEqual(persistent.main(timer_factory=FakeTimer), "serving")
        controller = getattr(builtins, persistent.CONTROLLER_KEY)
        self.assertTrue(controller.running())
        self.assertEqual(controller.timer.interval, persistent.TICK_S)
        self.assertEqual(persistent.main(timer_factory=FakeTimer), "stopped")
        self.assertEqual(controller.timer.invalidated, 1)
        self.assertIsNone(getattr(builtins, persistent.CONTROLLER_KEY))
        self.assertIn(controller, getattr(builtins, persistent.RETIRED_KEY))
        self.assertEqual(persistent.main(timer_factory=FakeTimer), "serving")
        getattr(builtins, persistent.CONTROLLER_KEY).stop("test")

    def test_autostart_never_toggles_a_running_bridge_off(self):
        self._main_root()
        persistent.main(timer_factory=FakeTimer)
        persistent.MARVELOUS_MCP_AUTOSTART = True
        try:
            self.assertEqual(persistent.main(timer_factory=FakeTimer), "already_running")
            self.assertTrue(getattr(builtins, persistent.CONTROLLER_KEY).running())
        finally:
            del persistent.MARVELOUS_MCP_AUTOSTART
            getattr(builtins, persistent.CONTROLLER_KEY).stop("test")

    def _marker(self, root, pid=None, expires_in=10):
        marker = Path(root) / "runtime" / persistent.AUTOSTART_MARKER
        marker.write_text(json.dumps({"schema_version": "1", "pid": os.getpid() if pid is None else pid, "expires_at": time.time() + expires_in}))
        return marker

    def test_helper_press_with_fresh_marker_never_stops_a_running_bridge(self):
        root = self._main_root()
        persistent.main(timer_factory=FakeTimer)
        marker = self._marker(root)
        persistent.MARVELOUS_MCP_PLUGIN = True
        try:
            self.assertEqual(persistent.main(timer_factory=FakeTimer), "already_running")
            self.assertTrue(getattr(builtins, persistent.CONTROLLER_KEY).running())
            self.assertFalse(marker.exists())
            # The marker is single use: the next press is the user's stop toggle again.
            self.assertEqual(persistent.main(timer_factory=FakeTimer), "stopped")
        finally:
            del persistent.MARVELOUS_MCP_PLUGIN

    def test_stale_or_foreign_marker_is_removed_and_the_press_toggles(self):
        for pid, expires_in in ((os.getpid(), -1), (os.getpid() + 100000, 10)):
            root = self._main_root()
            persistent.main(timer_factory=FakeTimer)
            marker = self._marker(root, pid=pid, expires_in=expires_in)
            persistent.MARVELOUS_MCP_PLUGIN = True
            try:
                self.assertEqual(persistent.main(timer_factory=FakeTimer), "stopped")
                self.assertFalse(marker.exists())
            finally:
                del persistent.MARVELOUS_MCP_PLUGIN

    def test_helper_press_with_marker_starts_a_stopped_bridge(self):
        root = self._main_root()
        marker = self._marker(root)
        persistent.MARVELOUS_MCP_PLUGIN = True
        try:
            self.assertEqual(persistent.main(timer_factory=FakeTimer), "serving")
        finally:
            del persistent.MARVELOUS_MCP_PLUGIN
        self.assertFalse(marker.exists())
        getattr(builtins, persistent.CONTROLLER_KEY).stop("test")

    def test_plugin_click_queues_pending_request_without_toggling_running_bridge(self):
        root = self._main_root()
        persistent.main(timer_factory=FakeTimer)
        self._inbox(root, operation_id="helper-op")
        persistent.MARVELOUS_MCP_PLUGIN = True
        try:
            self.assertEqual(persistent.main(timer_factory=FakeTimer), "one_shot_queued")
            controller = getattr(builtins, persistent.CONTROLLER_KEY)
            self.assertTrue(controller.running())
            self.assertEqual(controller.bridge.one_shot, "helper-op")
            # Without a pending request the same click is the user's stop toggle.
            (root / "runtime/outbox/helper-op.json").write_text("{}")
            self.assertEqual(persistent.main(timer_factory=FakeTimer), "stopped")
        finally:
            del persistent.MARVELOUS_MCP_PLUGIN

    def test_plugin_start_defers_pending_request_to_first_tick(self):
        root = self._main_root()
        self._inbox(root, operation_id="helper-op")
        persistent.MARVELOUS_MCP_PLUGIN = True
        try:
            self.assertEqual(persistent.main(timer_factory=FakeTimer), "serving")
        finally:
            del persistent.MARVELOUS_MCP_PLUGIN
        controller = getattr(builtins, persistent.CONTROLLER_KEY)
        self.assertEqual(controller.bridge.one_shot, "helper-op")
        self.assertFalse((root / "runtime/outbox/helper-op.json").exists())  # nothing ran inside the menu action
        controller.stop("test")

    def test_main_hands_over_from_the_legacy_pump_loop(self):
        self._main_root()
        setattr(builtins, persistent.LEGACY_ACTIVE_FLAG, True)
        self.assertEqual(persistent.main(timer_factory=FakeTimer), "serving")
        self.assertTrue(getattr(builtins, persistent.LEGACY_STOP_FLAG))
        controller = getattr(builtins, persistent.CONTROLLER_KEY)
        self.assertGreater(controller.bridge.force_heartbeat_until, controller.bridge.clock())
        controller.stop("test")

    def test_controller_retires_timer_when_tick_ends(self):
        h = Harness(self.temp.name)
        controller = persistent.Controller(h.bridge, timer_factory=FakeTimer, nap_guard_factory=None)
        setattr(builtins, persistent.CONTROLLER_KEY, controller)
        controller.fire(True, None)
        self.assertTrue(controller.running())
        (h.root / "runtime/persistent-bridge.stop").write_text("")
        controller.fire(True, None)
        self.assertFalse(controller.running())
        self.assertEqual(controller.timer.invalidated, 1)
        self.assertIsNone(getattr(builtins, persistent.CONTROLLER_KEY))

    def test_controller_ticks_fast_only_shortly_after_serving(self):
        h = Harness(self.temp.name)
        controller = persistent.Controller(h.bridge, timer_factory=FakeTimer, nap_guard_factory=None)
        controller.fire(True, None)
        self.assertEqual(controller.timer.soon, [])  # idle: the 20 ms interval stays
        h.request("op-hot")
        controller.fire(True, None)
        self.assertEqual(h.dispatched, ["op-hot"])
        self.assertEqual(controller.timer.soon, [persistent.HOT_TICK_S])
        h.clock.now += persistent.HOT_WINDOW_S + 0.1
        controller.fire(True, None)
        self.assertEqual(controller.timer.soon, [persistent.HOT_TICK_S])

    def test_controller_survives_a_raising_tick(self):
        h = Harness(self.temp.name)
        controller = persistent.Controller(h.bridge, timer_factory=FakeTimer, nap_guard_factory=None)
        h.bridge.tick = lambda *_: (_ for _ in ()).throw(ValueError("tick boom"))
        controller.fire(True, None)
        self.assertTrue(controller.running())
        self.assertEqual(h.bridge.errors, 1)
        controller.stop("test")


@unittest.skipUnless(sys.platform == "darwin", "CoreFoundation run loop")
class AppNapGuardTest(unittest.TestCase):
    def test_activity_begins_and_ends(self):
        guard = persistent.AppNapGuard()
        self.assertTrue(guard.token)
        guard.end()
        self.assertIsNone(guard.token)
        guard.end()  # idempotent


@unittest.skipUnless(sys.platform == "darwin", "CoreFoundation run loop")
class RunLoopTimerTest(unittest.TestCase):
    """Real CFRunLoopTimer in this process: default mode executes, other modes only report."""

    def test_timer_reports_default_and_other_common_modes(self):
        cf = ctypes.CDLL(persistent.CORE_FOUNDATION)
        cf.CFRunLoopRunInMode.restype = ctypes.c_int32
        cf.CFRunLoopRunInMode.argtypes = [ctypes.c_void_p, ctypes.c_double, ctypes.c_ubyte]
        cf.CFRunLoopGetCurrent.restype = ctypes.c_void_p
        cf.CFRunLoopAddCommonMode.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        cf.CFStringCreateWithCString.restype = ctypes.c_void_p
        cf.CFStringCreateWithCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint32]
        default_mode = ctypes.c_void_p.in_dll(cf, "kCFRunLoopDefaultMode").value
        tracking = cf.CFStringCreateWithCString(None, b"MarvelousTestTrackingMode", 0x08000100)
        cf.CFRunLoopAddCommonMode(cf.CFRunLoopGetCurrent(), tracking)
        fires, errors = [], []
        timer = persistent.RunLoopTimer(0.01, lambda default, mode: fires.append((default, mode)), errors.append)
        try:
            cf.CFRunLoopRunInMode(default_mode, 0.08, 0)
            cf.CFRunLoopRunInMode(tracking, 0.08, 0)
        finally:
            timer.invalidate()
        count = len(fires)
        cf.CFRunLoopRunInMode(default_mode, 0.05, 0)
        # Bringing the next fire forward works on a real timer (hot tick after serving).
        quick = []
        slow = persistent.RunLoopTimer(5.0, lambda default, mode: quick.append(default), errors.append)
        try:
            slow.fire_soon(0.005)
            cf.CFRunLoopRunInMode(default_mode, 0.1, 0)
        finally:
            slow.invalidate()
        self.assertEqual(quick, [True])
        self.assertEqual(errors, [])
        self.assertIn((True, "kCFRunLoopDefaultMode"), fires)
        self.assertIn((False, "MarvelousTestTrackingMode"), fires)
        self.assertEqual(len(fires), count, "an invalidated timer must never fire again")


if __name__ == "__main__":
    unittest.main()
