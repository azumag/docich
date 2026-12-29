#!/usr/bin/env node
// Install a capture-phase key scroll guard in an already opened game page.
// This is a fixed reviewed expression against the runtime's loopback DevTools
// endpoint; no page data, credentials, or caller-supplied JavaScript crosses
// this boundary.  The helper is intentionally small because browser-game
// control itself remains on the normal X11 input path.

const [portText, expectedUrl] = process.argv.slice(2);
const port = Number(portText);
if (!Number.isInteger(port) || port < 1 || port > 65535 || !expectedUrl) {
  process.exit(2);
}

const expression = `(() => {
  const gameControlCodes = new Set([
    "Space",
    "ArrowUp",
    "ArrowDown",
    "ArrowLeft",
    "ArrowRight",
  ]);
  const isEditingTarget = (target) => (
    target instanceof HTMLElement
    && (target.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(target.tagName))
  );
  if (!window.__docichGameKeyScrollGuard) {
    window.addEventListener("keydown", (event) => {
      if (!isEditingTarget(event.target) && gameControlCodes.has(event.code)) {
        event.preventDefault();
      }
    }, { capture: true });
    window.__docichGameKeyScrollGuard = true;
  }
  if ("scrollRestoration" in history) {
    history.scrollRestoration = "manual";
  }
  window.addEventListener("load", () => window.scrollTo(0, 0), { once: true });
  window.scrollTo(0, 0);
  return true;
})()`;

function fail() {
  process.exit(1);
}

function evaluateExpression(wsUrl) {
  return new Promise((resolve) => {
    const ws = new WebSocket(wsUrl);
    const finish = (value) => {
      try { ws.close(); } catch {}
      resolve(value);
    };
    ws.addEventListener("open", () => {
      ws.send(JSON.stringify({
        id: 1,
        method: "Runtime.evaluate",
        params: { expression, returnByValue: true },
      }));
    });
    ws.addEventListener("message", (event) => {
      try {
        const message = JSON.parse(String(event.data));
        if (message.id === 1) {
          finish(!message.error && message.result?.result?.value === true);
        }
      } catch {
        finish(false);
      }
    });
    ws.addEventListener("error", () => finish(false));
    ws.addEventListener("close", () => finish(false));
  });
}

const timeout = setTimeout(fail, 2500);
try {
  const response = await fetch(`http://127.0.0.1:${port}/json`);
  if (!response.ok) fail();
  const pages = await response.json();
  const page = Array.isArray(pages)
    ? pages.find((entry) => entry && entry.type === "page" && String(entry.url || "").includes(expectedUrl))
    : undefined;
  if (!page || typeof page.webSocketDebuggerUrl !== "string") fail();

  // This deliberately applies only to the already open document.  A full
  // renderer reload is outside the normal corner contract; the upstream page
  // fix remains the durable reload guard.
  const ok = await evaluateExpression(page.webSocketDebuggerUrl);
  clearTimeout(timeout);
  process.exit(ok ? 0 : 1);
} catch {
  clearTimeout(timeout);
  fail();
}
