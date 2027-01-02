"""Static contract for the loopback DevTools browser scroll guard."""

import base64
import glob
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import subprocess
import threading
import time

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "browser" / "prevent_game_key_scroll.mjs"


def _node():
    node = shutil.which("node")
    if node:
        return node
    candidates = sorted(glob.glob(os.path.expanduser("~/.nvm/versions/node/*/bin/node")))
    return candidates[-1] if candidates else None


def test_scroll_guard_script_syntax_and_usage_are_bounded():
    node = _node()
    if node is None:
        pytest.skip("node runtime unavailable")
    check = subprocess.run(
        [node, "--check", str(SCRIPT)], capture_output=True, text=True, timeout=5,
    )
    assert check.returncode == 0
    usage = subprocess.run(
        [node, str(SCRIPT)], capture_output=True, text=True, timeout=5,
    )
    assert usage.returncode == 2
    assert usage.stdout == ""
    assert usage.stderr == ""


def test_scroll_guard_optional_arguments_default_to_disabled():
    node = _node()
    if node is None:
        pytest.skip("node runtime unavailable")
    # Port 1 is normally closed.  The assertion is not about the probe result
    # (always failure here); it proves the two-argument legacy shape passes
    # argument validation instead of exiting 2 through Number(undefined)=NaN.
    probe = subprocess.run(
        [node, str(SCRIPT), "1", "docich-test.invalid"],
        capture_output=True, text=True, timeout=5,
    )
    assert probe.returncode == 1
    assert probe.stdout == ""
    assert probe.stderr == ""


def test_scroll_reset_follows_prevent_game_key_scroll_opt_in():
    text = SCRIPT.read_text()
    assert '  if (PREVENT_GAME_KEY_SCROLL) {\n    window.addEventListener("load", () => window.scrollTo(0, 0), { once: true });' in text
    assert text.count('window.addEventListener("load", () => window.scrollTo(0, 0), { once: true });') == 1


class _FakeDevTools:
    """Minimal loopback DevTools: /json plus bounded page-command websocket replies."""

    def __init__(self, answers, delay_s=0.0, backing_answers=None):
        self.answers = list(answers)
        self.delay_s = delay_s
        self.backing_answers = list(backing_answers or [{
            "committed": True, "width": 640, "height": 420,
            "patch": "640x420", "reloadMarked": False,
        }])
        self.expressions = []
        self.cdp_methods = []
        self.preboot_sources = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *_args):
                pass

            def do_GET(self):
                if self.path == "/json":
                    port = self.server.server_address[1]
                    body = json.dumps([{
                        "type": "page", "url": "https://game.invalid/main.html",
                        "webSocketDebuggerUrl": f"ws://127.0.0.1:{port}/page",
                    }]).encode()
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                key = self.headers["Sec-WebSocket-Key"]
                accept = base64.b64encode(hashlib.sha1(
                    (key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()
                ).digest()).decode()
                self.send_response(101)
                self.send_header("Upgrade", "websocket")
                self.send_header("Connection", "Upgrade")
                self.send_header("Sec-WebSocket-Accept", accept)
                self.end_headers()
                self.close_connection = True
                while True:
                    frame = self._read_frame()
                    if frame is None:
                        break
                    message = json.loads(frame)
                    method = message.get("method")
                    message_id = message.get("id")
                    params = message.get("params") or {}
                    expression = params.get("expression", "")
                    outer.cdp_methods.append(method)
                    if method == "Page.addScriptToEvaluateOnNewDocument":
                        outer.preboot_sources.append(params.get("source", ""))
                        value = {"identifier": "fake-preboot"}
                    elif method == "Page.enable" or method == "Page.reload":
                        value = {}
                    elif "reloadMarked" in expression:
                        backing = outer.backing_answers.pop(0) if len(outer.backing_answers) > 1 else outer.backing_answers[0]
                        value = {"result": {"value": backing}}
                    elif "sessionStorage.setItem" in expression:
                        value = {"result": {"value": True}}
                    elif method == "Runtime.evaluate":
                        outer.expressions.append(expression)
                        answer = outer.answers.pop(0) if len(outer.answers) > 1 else outer.answers[0]
                        time.sleep(outer.delay_s)
                        value = {"result": {"value": answer}}
                    else:
                        value = {}
                    self._write_frame(json.dumps({"id": message_id, "result": value}).encode())

            def _read_exact(self, size):
                data = self.rfile.read(size)
                return data if len(data) == size else None

            def _read_frame(self):
                header = self._read_exact(2)
                if header is None:
                    return None
                opcode = header[0] & 0x0F
                size = header[1] & 0x7F
                if size == 126:
                    extended = self._read_exact(2)
                    if extended is None:
                        return None
                    size = int.from_bytes(extended, "big")
                elif size == 127:
                    extended = self._read_exact(8)
                    if extended is None:
                        return None
                    size = int.from_bytes(extended, "big")
                mask = self._read_exact(4)
                data = self._read_exact(size)
                if mask is None or data is None or opcode == 8:
                    return None
                return bytes(b ^ mask[i % 4] for i, b in enumerate(data))

            def _write_frame(self, payload):
                if len(payload) < 126:
                    header = bytes([0x81, len(payload)])
                elif len(payload) < 65536:
                    header = bytes([0x81, 126]) + len(payload).to_bytes(2, "big")
                else:
                    header = bytes([0x81, 127]) + len(payload).to_bytes(8, "big")
                self.wfile.write(header + payload)
                self.wfile.flush()

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.server.block_on_close = False
        self.port = self.server.server_address[1]

    def __enter__(self):
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *_exc):
        self.server.shutdown()
        self.server.server_close()

    def install(self, node, budget_ms):
        return subprocess.run(
            [node, str(SCRIPT), str(self.port), "https://game.invalid/main.html",
             "1", "1", "640", "420", str(budget_ms)],
            capture_output=True, text=True, timeout=30,
        ).returncode


def _require_node():
    node = _node()
    if node is None:
        pytest.skip("node runtime unavailable")
    return node


def test_install_retries_until_the_page_confirms_the_hook():
    with _FakeDevTools([False, False, True]) as devtools:
        assert devtools.install(_require_node(), 20000) == 0
        assert len(devtools.expressions) == 3


def test_install_survives_an_answer_slower_than_the_old_slice():
    # The page main thread was still busy when the 0.4s slice expired on air.
    with _FakeDevTools([True], delay_s=1.0) as devtools:
        assert devtools.install(_require_node(), 20000) == 0


def test_backing_override_uses_one_preboot_reload_before_hook_install():
    node = _require_node()
    stock = {"committed": True, "width": 640, "height": 410, "patch": "", "reloadMarked": False}
    corrected = {"committed": True, "width": 640, "height": 420, "patch": "640x420", "reloadMarked": True}
    with _FakeDevTools([True], backing_answers=[stock, corrected]) as devtools:
        assert devtools.install(node, 20000) == 0
        assert devtools.cdp_methods.count("Page.addScriptToEvaluateOnNewDocument") == 1
        assert devtools.cdp_methods.count("Page.reload") == 1
        assert len(devtools.preboot_sources) == 1
        assert 'item.name === "runWithFS"' in devtools.preboot_sources[0]
        assert "ENV.HSP_SX = String(WIDTH)" in devtools.preboot_sources[0]
        assert len(devtools.expressions) == 1


def test_install_fails_within_its_budget_when_never_confirmed():
    with _FakeDevTools([False]) as devtools:
        assert devtools.install(_require_node(), 1000) == 1


@pytest.mark.parametrize("href", ["about:blank", "https://game.invalid/main.html"])
def test_hook_is_not_confirmed_without_target_document_and_canvas(href):
    node = _require_node()
    with _FakeDevTools([True]) as devtools:
        assert devtools.install(node, 20000) == 0
        expression = devtools.expressions[0]
    stub = """
    globalThis.location = { href: HREF };
    globalThis.HTMLCanvasElement = class {};
    globalThis.history = {};
    globalThis.window = { addEventListener() {}, scrollTo() {}, setTimeout() {} };
    globalThis.document = {
      getElementById: () => null, createElement: () => ({}),
      documentElement: { appendChild() {} },
    };
    """.replace("HREF", json.dumps(href))
    result = subprocess.run(
        [node, "-e", stub + "console.log((0, eval)(" + json.dumps(expression) + "))"],
        capture_output=True, text=True, timeout=15,
    )
    assert result.stdout.strip() == "false", result.stderr


def test_canvas_observers_attach_when_canvas_appears_after_first_hook_retry():
    node = _require_node()
    with _FakeDevTools([True]) as devtools:
        assert devtools.install(node, 20000) == 0
        expression = devtools.expressions[0]
    stub = """
    globalThis.location = { href: "https://game.invalid/main.html" };
    globalThis.HTMLCanvasElement = class {
      constructor() { this.width = 640; this.height = 420; this.style = {}; }
    };
    const resizeSeen = [];
    const mutationSeen = [];
    globalThis.ResizeObserver = class {
      constructor(callback) { this.callback = callback; }
      observe(target) { resizeSeen.push(target); }
      disconnect() {}
    };
    globalThis.MutationObserver = class {
      constructor(callback) { this.callback = callback; }
      observe(target) { mutationSeen.push(target); }
      disconnect() {}
    };
    globalThis.history = {};
    let canvas = null;
    globalThis.window = {
      addEventListener() {}, scrollTo() {}, setTimeout() {},
      innerWidth: 1280, innerHeight: 840,
      ResizeObserver: globalThis.ResizeObserver,
      MutationObserver: globalThis.MutationObserver,
      __docichHspDisplayPatch: "640x420",
    };
    globalThis.document = {
      getElementById: (id) => id === "canvas" ? canvas : null,
      createElement: () => ({}),
      documentElement: { appendChild() {} },
    };
    const expression = EXPRESSION;
    const first = (0, eval)(expression);
    canvas = new globalThis.HTMLCanvasElement();
    const second = (0, eval)(expression);
    console.log(JSON.stringify([first, second, resizeSeen.length, mutationSeen.length]));
    """.replace("EXPRESSION", json.dumps(expression))
    result = subprocess.run(
        [node, "-e", stub], capture_output=True, text=True, timeout=15,
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == [False, True, 1, 1]
