"""共通オーバーレイの重なり順: yield PiP を全画面コーナーの手前に保つ。

2027-01-01 の mystery コーナーでは、stacking ループが present に above を付けた
時点で PiP が 1280x720 の present に完全に隠れていた。実 xfwm4 の挙動は隔離 X で
確認済みで、ここではコマンドの判定と順序を stub で固定する。
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
LIB = ROOT / "lib" / "shared_overlay_stacking.sh"
RUNNER = ROOT / "bin" / "docich-shared-overlay-run"

OVERLAY, PRESENT, GAME = 0x600004, 0x1600002, 0xE00004

# state.json を X サーバの代わりにする。フォーカス中の窓は同じ層の最上位という
# xfwm4 の規則のうち、判定に要る範囲だけを再現する。
STUB = f'''#!{sys.executable}
import json, os, sys
from pathlib import Path
path = Path(os.environ["STACK_STATE"])
s = json.loads(path.read_text())
tool, args = Path(sys.argv[0]).name, sys.argv[1:]
def raise_(wid):
    s["stack"].remove(wid); s["stack"].append(wid)
if tool == "xdotool" and args[0] == "search":
    prefix = args[args.index("--name") + 1].lstrip("^")
    for wid, name in s["names"].items():
        if name.startswith(prefix):
            print(wid)
elif tool == "xdotool" and args[0] == "getwindowfocus":
    print(s["focus"])
elif tool == "xprop" and "-root" in args:
    print("_NET_CLIENT_LIST_STACKING(WINDOW): window id # "
          + ", ".join(hex(w) for w in s["stack"]))
elif tool == "xprop":
    states = s["state"].get(args[args.index("-id") + 1], [])
    print("_NET_WM_STATE(ATOM) = " + ", ".join("_NET_WM_STATE_" + v for v in states))
else:
    s["log"].append([tool, *args])
    if tool == "xdotool" and args[0] == "windowraise":
        raise_(int(args[1])); s["focus"] = int(args[1])
    elif tool == "xdotool" and args[0] == "windowfocus":
        s["focus"] = int(args[1])
    elif tool == "wmctrl" and args[-1] == "add,above":
        s["state"].setdefault(args[2], []).append("ABOVE"); raise_(int(args[2]))
    path.write_text(json.dumps(s))
'''


@unittest.skipIf(shutil.which("bash") is None, "bash is not installed")
class SharedOverlayStackingTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="docich-stacking-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        for tool in ("xdotool", "xprop", "wmctrl"):
            stub = self.tmp / tool
            stub.write_text(STUB, encoding="utf-8")
            stub.chmod(0o755)

    def run_ticks(self, *, stack, game_state, present_state=(), ticks=1, focus=PRESENT):
        names = {OVERLAY: "Shared overlay - Chromium",
                 PRESENT: "docich-present-g1-abc",
                 GAME: "Unity WebGL Player | soren-game"}
        state = self.tmp / "state.json"
        state.write_text(json.dumps({
            "names": {str(w): names[w] for w in stack}, "stack": list(stack),
            "state": {str(OVERLAY): ["FULLSCREEN"], str(GAME): list(game_state),
                      str(PRESENT): list(present_state)},
            "focus": focus, "log": []}), encoding="utf-8")
        script = f'source "{LIB}"; ' + "shared_overlay_restack_once; " * ticks
        subprocess.run(["bash", "-c", script], check=True, timeout=60, env={
            **os.environ, "PATH": f"{self.tmp}:{os.environ['PATH']}",
            "STACK_STATE": str(state)})
        return json.loads(state.read_text(encoding="utf-8"))

    def raises(self, state):
        return [c for c in state["log"] if c[:2] == ["xdotool", "windowraise"]]

    def test_pip_returns_above_new_presenter_and_focus_is_restored(self):
        result = self.run_ticks(stack=[OVERLAY, PRESENT, GAME], game_state=["ABOVE"])
        self.assertEqual(result["stack"], [OVERLAY, PRESENT, GAME])
        self.assertIn("ABOVE", result["state"][str(PRESENT)])
        self.assertEqual(result["focus"], PRESENT)
        self.assertEqual(len(self.raises(result)), 1)

    def test_settled_order_is_not_raised_again(self):
        result = self.run_ticks(stack=[OVERLAY, PRESENT, GAME],
                                game_state=["ABOVE"], ticks=3)
        self.assertEqual(len(self.raises(result)), 1)
        self.assertEqual(result["stack"][-1], GAME)

    def test_fullscreen_or_parked_game_is_never_raised(self):
        for game_state in (["FULLSCREEN"], ["BELOW"], []):
            with self.subTest(game_state=game_state):
                result = self.run_ticks(stack=[OVERLAY, GAME, PRESENT],
                                        game_state=game_state)
                self.assertEqual(self.raises(result), [])
                self.assertEqual(result["stack"][-1], PRESENT)

    def test_without_presenter_the_game_is_untouched(self):
        result = self.run_ticks(stack=[OVERLAY, GAME], game_state=["ABOVE"], focus=GAME)
        self.assertEqual(self.raises(result), [])

    def test_runner_uses_the_helper(self):
        source = RUNNER.read_text(encoding="utf-8")
        self.assertIn('source "$ROOT/lib/shared_overlay_stacking.sh"', source)
        self.assertIn("shared_overlay_restack_once", source)


if __name__ == "__main__":
    unittest.main()
