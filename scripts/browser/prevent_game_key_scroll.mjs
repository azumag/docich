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

const expression = `(() => {
  // DevTools can list the target URL before that document is committed.  A
  // hook placed in the outgoing document would vanish, so report a retry.
  if (!location.href.includes(${JSON.stringify(expectedUrl)})) return false;
  const FIT_GAME_CANVAS = ${fitGameCanvas ? "true" : "false"};
  const PREVENT_GAME_KEY_SCROLL = ${preventGameKeyScroll ? "true" : "false"};
  const CANVAS_BACKING_WIDTH = ${canvasBackingWidth};
  const CANVAS_BACKING_HEIGHT = ${canvasBackingHeight};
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
      // Some HSP pages declare a backing canvas a few pixels shorter than the
      // logical screen.  Restoring the reviewed backing size here lets the
      // wasm renderer paint the bottom rows; CSS scaling the short canvas
      // cannot recover pixels that were never rendered.
      if (CANVAS_BACKING_WIDTH > 0 && canvas.width !== CANVAS_BACKING_WIDTH) canvas.width = CANVAS_BACKING_WIDTH;
      if (CANVAS_BACKING_HEIGHT > 0 && canvas.height !== CANVAS_BACKING_HEIGHT) canvas.height = CANVAS_BACKING_HEIGHT;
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
      // fitting passes.  Attribute observation reapplies the reviewed backing
      // size at that reset point; fitCanvas writes only on mismatch, so this
      // observer cannot recurse through its own correction.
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
      && (CANVAS_BACKING_HEIGHT === 0 || fitted.height === CANVAS_BACKING_HEIGHT);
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
    // This deliberately applies only to the already open document.  A full
    // renderer reload is outside the normal corner contract; the upstream page
    // fix remains the durable reload guard.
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
