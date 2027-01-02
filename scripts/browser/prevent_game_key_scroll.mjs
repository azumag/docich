#!/usr/bin/env node
// Install a capture-phase key scroll guard in an already opened game page.
// This is a fixed reviewed expression against the runtime's loopback DevTools
// endpoint; no page data, credentials, or caller-supplied JavaScript crosses
// this boundary.  The helper is intentionally small because browser-game
// control itself remains on the normal X11 input path.

const [portText, expectedUrl, fitGameCanvasText, preventGameKeyScrollText, canvasBackingWidthText, canvasBackingHeightText, budgetMsText] = process.argv.slice(2);
// The first two arguments identify the page; the feature flags and optional
// backing override are independent opt-ins.  Treat omitted optional values as
// disabled/zero instead of Number(undefined) -> NaN, so older callers fail or
// succeed for the page probe itself rather than for argument-shape drift.
const fitGameCanvas = fitGameCanvasText === "1";
const preventGameKeyScroll = preventGameKeyScrollText === "1";
const canvasBackingWidth = Number(canvasBackingWidthText ?? "0");
const canvasBackingHeight = Number(canvasBackingHeightText ?? "0");
// The page may still be navigating or compiling wasm, so attempts repeat until
// this total budget ends.  Each attempt is bounded separately.
const budgetMs = Number(budgetMsText ?? "2500");
const ATTEMPT_TIMEOUT_MS = 3000;
const RETRY_DELAY_MS = 200;
const port = Number(portText);
if (!Number.isInteger(port) || port < 1 || port > 65535 || !expectedUrl
  || !Number.isInteger(canvasBackingWidth) || canvasBackingWidth < 0
  || !Number.isInteger(canvasBackingHeight) || canvasBackingHeight < 0
  || !Number.isInteger(budgetMs) || budgetMs < 1 || budgetMs > 60000) {
  process.exit(2);
}
const canvasBackingRequested = canvasBackingWidth > 0 && canvasBackingHeight > 0;
const canvasBackingMarker = `${canvasBackingWidth}x${canvasBackingHeight}`;
const canvasBackingReloadKey = `docich-hsp-backing-reload:${canvasBackingMarker}`;
const retainedPrebootSockets = [];
// HSP copies ENV exactly once while the runtime starts.  Changing the canvas
// backing after that point resizes only the drawing buffer: the GL viewport
// remains at the startup size and the picture is shifted inside the larger
// canvas.  The backing override therefore has to be present before runWithFS
// assigns the page's stock HSP_SX/HSP_SY values.  Module.preRun callbacks are
// moved with shift() into an internal unshift() queue, so they execute in
// reverse insertion order.  Insert this patch immediately before runWithFS in
// the public array; it then runs immediately after runWithFS and before the
// runtime reads ENV.  Array.push is restored as soon as the interception has
// fired, with a short fail-safe because the inline page performs this push
// during initial HTML parsing.
const hspBackingPrebootSource = `(() => {
  const WIDTH = ${canvasBackingWidth};
  const HEIGHT = ${canvasBackingHeight};
  const MARKER = ${JSON.stringify(canvasBackingMarker)};
  const originalPush = Array.prototype.push;
  let restored = false;
  const restore = () => {
    if (!restored) {
      Array.prototype.push = originalPush;
      restored = true;
    }
  };
  const patchEnvironment = () => {
    try {
      if (typeof ENV !== "undefined" && ENV && typeof ENV === "object") {
        ENV.HSP_SX = String(WIDTH);
        ENV.HSP_SY = String(HEIGHT);
        if (typeof getEnvStrings === "function") getEnvStrings.strings = undefined;
        window.__docichHspDisplayPatch = MARKER;
      }
    } catch (_) { /* presentation patch is best effort */ }
  };
  const interceptedPush = function (...items) {
    const result = originalPush.apply(this, items);
    try {
      if (items.some((item) => typeof item === "function" && item.name === "runWithFS")) {
        this.splice(Math.max(0, this.length - items.length), 0, patchEnvironment);
        restore();
      }
    } catch (_) {
      restore();
    }
    return result;
  };
  Array.prototype.push = interceptedPush;
  window.setTimeout(restore, 5000);
})()`;

const expression = `(() => {
  // DevTools can list the target URL before that document is committed.  A
  // hook placed in the outgoing document would vanish, so report a retry.
  if (!location.href.includes(${JSON.stringify(expectedUrl)})) return false;
  const FIT_GAME_CANVAS = ${fitGameCanvas ? "true" : "false"};
  const PREVENT_GAME_KEY_SCROLL = ${preventGameKeyScroll ? "true" : "false"};
  const CANVAS_BACKING_WIDTH = ${canvasBackingWidth};
  const CANVAS_BACKING_HEIGHT = ${canvasBackingHeight};
  const CANVAS_BACKING_MARKER = ${JSON.stringify(canvasBackingMarker)};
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
  if (PREVENT_GAME_KEY_SCROLL && !window.__docichGameKeyScrollGuard) {
    window.addEventListener("keydown", (event) => {
      if (!isEditingTarget(event.target) && gameControlCodes.has(event.code)) {
        event.preventDefault();
      }
    }, { capture: true });
    window.__docichGameKeyScrollGuard = true;
  }
  if (PREVENT_GAME_KEY_SCROLL && "scrollRestoration" in history) {
    history.scrollRestoration = "manual";
  }
  if (PREVENT_GAME_KEY_SCROLL) {
    window.addEventListener("load", () => window.scrollTo(0, 0), { once: true });
    window.scrollTo(0, 0);
  }
  if (FIT_GAME_CANVAS) {
    if (!document.getElementById("docich-game-canvas-fit")) {
      const style = document.createElement("style");
      style.id = "docich-game-canvas-fit";
      // Pillarbox/letterbox space is part of the broadcast viewport, not page
      // content.  Keep it black and center the canvas there; the contain-fit
      // contract requires centered black margins, and the gameplay probes use
      // the same centered geometry.
      style.textContent = [
        "html { background-color: black !important; }",
        "body { margin: 0 !important; overflow: hidden !important; background-color: black !important; }",
        "body > *:not(.emscripten_border):not(#hsp3dishFontCanvas):not(#hsp3dishFontDiv) { display: none !important; }",
        ".emscripten_border { position: fixed !important; inset: 0 !important; display: flex !important; align-items: center !important; justify-content: center !important; border: 0 !important; margin: 0 !important; background-color: black !important; }",
        "canvas.emscripten { display: block !important; image-rendering: pixelated !important; }",
      ].join("\\n");
      document.documentElement.appendChild(style);
    }
    const fitCanvas = () => {
      const canvas = document.getElementById("canvas");
      if (!(canvas instanceof HTMLCanvasElement)) return;
      // The backing override is applied before HSP runtime startup by the
      // preboot hook.  Never rewrite canvas.width/height here: doing so after
      // startup leaves the GL viewport at the old size and shifts the picture
      // inside the larger drawing buffer.
      const baseWidth = canvas.width;
      const baseHeight = canvas.height;
      if (!(baseWidth > 0) || !(baseHeight > 0)) return;
      const scale = Math.min(window.innerWidth / baseWidth, window.innerHeight / baseHeight);
      canvas.style.width = scale > 0 ? String(baseWidth * scale) + "px" : "";
      canvas.style.height = scale > 0 ? String(baseHeight * scale) + "px" : "";
    };
    if (!window.__docichGameCanvasFit) {
      window.addEventListener("resize", fitCanvas);
      const resizeObserver = "ResizeObserver" in window ? new ResizeObserver(fitCanvas) : null;
      // HSP/wasm startup can rewrite the backing width/height after the timed
      // fitting passes.  Attribute observation only reapplies the CSS fit at
      // that reset point; the backing size itself belongs to the preboot hook.
      const attributeObserver = "MutationObserver" in window ? new MutationObserver(fitCanvas) : null;
      const attached = { resize: null, attribute: null };
      const attachCanvasObservers = () => {
        const canvas = document.getElementById("canvas");
        if (!(canvas instanceof HTMLCanvasElement)) return;
        if (resizeObserver && attached.resize !== canvas) {
          resizeObserver.disconnect();
          resizeObserver.observe(canvas);
          attached.resize = canvas;
        }
        if (attributeObserver && attached.attribute !== canvas) {
          attributeObserver.disconnect();
          attributeObserver.observe(canvas, {
            attributes: true,
            attributeFilter: ["width", "height"],
          });
          attached.attribute = canvas;
        }
      };
      // A first hook attempt can run before the HSP runtime creates #canvas.
      // Keep the attach closure on window because each DevTools evaluation is
      // a fresh lexical scope; otherwise the one-shot install flag would make
      // later retries skip observer setup permanently.
      window.__docichGameCanvasFitAttach = attachCanvasObservers;
      attachCanvasObservers();
      window.addEventListener("load", attachCanvasObservers, { once: true });
      for (const delay of [100, 500, 1500, 4000]) {
        window.setTimeout(() => {
          attachCanvasObservers();
          fitCanvas();
        }, delay);
      }
      window.__docichGameCanvasFit = true;
    }
    if (typeof window.__docichGameCanvasFitAttach === "function") {
      window.__docichGameCanvasFitAttach();
    }
    fitCanvas();
    const fitted = document.getElementById("canvas");
    return fitted instanceof HTMLCanvasElement
      && fitted.style.width !== "" && fitted.style.height !== ""
      && (CANVAS_BACKING_WIDTH === 0 || fitted.width === CANVAS_BACKING_WIDTH)
      && (CANVAS_BACKING_HEIGHT === 0 || fitted.height === CANVAS_BACKING_HEIGHT)
      && (CANVAS_BACKING_WIDTH === 0 || window.__docichHspDisplayPatch === CANVAS_BACKING_MARKER);
  }
  return true;
})()`;

function evaluateExpression(wsUrl) {
  return new Promise((resolve) => {
    const ws = new WebSocket(wsUrl);
    const timer = setTimeout(() => finish(false), ATTEMPT_TIMEOUT_MS);
    const finish = (value) => {
      clearTimeout(timer);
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

const backingStatusExpression = `(() => {
  if (!location.href.includes(${JSON.stringify(expectedUrl)})) return { committed: false };
  const canvas = document.getElementById("canvas");
  let reloadMarked = false;
  try {
    reloadMarked = sessionStorage.getItem(${JSON.stringify(canvasBackingReloadKey)}) === "1";
  } catch (_) { reloadMarked = false; }
  return {
    committed: true,
    width: canvas instanceof HTMLCanvasElement ? canvas.width : 0,
    height: canvas instanceof HTMLCanvasElement ? canvas.height : 0,
    patch: window.__docichHspDisplayPatch || "",
    reloadMarked,
  };
})()`;

function ensureBackingRuntime(wsUrl) {
  return new Promise((resolve) => {
    const ws = new WebSocket(wsUrl);
    const timer = setTimeout(() => finish(false), ATTEMPT_TIMEOUT_MS);
    let finished = false;
    const finish = (value, keepOpen = false) => {
      if (finished) return;
      finished = true;
      clearTimeout(timer);
      // Chrome discards a session-owned preboot script if the DevTools session
      // closes before the reloaded document reaches script evaluation.  The
      // reload path therefore deliberately keeps this websocket open after
      // reporting a negative attempt.  Retaining the object is required as
      // well as keeping the process alive: otherwise the unresolved closure can
      // be collected before the reloaded document evaluates the preboot hook.
      if (!keepOpen) {
        try { ws.close(); } catch {}
      } else {
        retainedPrebootSockets.push(ws);
      }
      resolve(value);
    };
    const send = (id, method, params) => {
      ws.send(JSON.stringify({ id, method, params }));
    };
    ws.addEventListener("open", () => {
      // Keep the page domain active for the whole reload session.  In the
      // measured Chrome build, a preboot script registered on a socket without
      // page lifecycle activity could be dropped before the reloaded document
      // evaluated it even while the socket remained open.
      send(9, "Page.enable", {});
      send(10, "Runtime.evaluate", {
        expression: backingStatusExpression,
        returnByValue: true,
      });
    });
    ws.addEventListener("message", (event) => {
      try {
        const message = JSON.parse(String(event.data));
        if (message.id === 10) {
          const status = message.result?.result?.value;
          if (message.error || !status || status.committed !== true) {
            finish(false);
            return;
          }
          if (status.width === canvasBackingWidth
            && status.height === canvasBackingHeight
            && status.patch === canvasBackingMarker) {
            finish(true);
            return;
          }
          // Never enter a reload loop.  The marker survives one same-tab
          // reload but not the fresh runtime profile used by a later corner.
          if (status.reloadMarked) {
            finish(false);
            return;
          }
          send(11, "Page.addScriptToEvaluateOnNewDocument", {
            source: hspBackingPrebootSource,
          });
          return;
        }
        if (message.id === 11) {
          if (message.error) {
            finish(false);
            return;
          }
          send(12, "Runtime.evaluate", {
            expression: `sessionStorage.setItem(${JSON.stringify(canvasBackingReloadKey)},"1"),true`,
            returnByValue: true,
          });
          return;
        }
        if (message.id === 12) {
          if (message.error || message.result?.result?.value !== true) {
            finish(false);
            return;
          }
          send(13, "Page.reload", { ignoreCache: false });
          return;
        }
        if (message.id === 13) {
          // The reloaded document still has to compile and pass validation, so
          // this attempt is negative even when the reload command succeeded.
          finish(false, true);
        }
      } catch {
        finish(false);
      }
    });
    ws.addEventListener("error", () => finish(false));
    ws.addEventListener("close", () => finish(false));
  });
}

async function attempt() {
  try {
    const response = await fetch(`http://127.0.0.1:${port}/json`, {
      signal: AbortSignal.timeout(ATTEMPT_TIMEOUT_MS),
    });
    if (!response.ok) return false;
    const pages = await response.json();
    const page = Array.isArray(pages)
      ? pages.find((entry) => entry && entry.type === "page" && String(entry.url || "").includes(expectedUrl))
      : undefined;
    if (!page || typeof page.webSocketDebuggerUrl !== "string") return false;
    // A backing override is meaningful only before HSP runtime startup.  One
    // bounded startup reload is therefore part of the presentation install;
    // after the runtime is healthy, the ordinary expression remains a hook in
    // the open document and no gameplay input crosses DevTools.
    if (canvasBackingRequested && !(await ensureBackingRuntime(page.webSocketDebuggerUrl))) {
      return false;
    }
    return await evaluateExpression(page.webSocketDebuggerUrl);
  } catch {
    return false;
  }
}

setTimeout(() => process.exit(1), budgetMs);
while (!(await attempt())) {
  await new Promise((resolve) => setTimeout(resolve, RETRY_DELAY_MS));
}
process.exit(0);
