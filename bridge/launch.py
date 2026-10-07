"""Fixed official MD plug-in entry ("Marvelous MCP Bridge"); no network loop and no arbitrary script input.

One click per MD session starts the bridge: it installs a run-loop timer and returns at
once, so the menu closes normally and MD stays fully usable. Clicking it again stops the
bridge. A still-unanswered one-shot helper request is answered on the bridge's first
idle tick, never inside the menu action.
"""
import os
import runpy

runpy.run_path(os.path.join(os.path.dirname(os.path.abspath(__file__)), "persistent_bridge.py"),
               init_globals={"MARVELOUS_MCP_PLUGIN": True}, run_name="__main__")
