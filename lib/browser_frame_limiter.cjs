// This function is serialized into the page by Playwright. Keep it completely
// self-contained: module-scope values are not available inside the browser.
function installAnimationFrameLimit(cfg) {
  if (!cfg || cfg.renderFps <= 0 || window.__sorenRenderLimiterInstalled) return;
  const nativeRequestAnimationFrame = window.requestAnimationFrame.bind(window);
  const nativeCancelAnimationFrame = window.cancelAnimationFrame.bind(window);
  const setTimer = typeof window.setTimeout === 'function'
    ? (callback, delay) => window.setTimeout(callback, delay)
    : (callback, delay) => setTimeout(callback, delay);
  const clearTimerHandle = typeof window.clearTimeout === 'function'
    ? (handle) => window.clearTimeout(handle)
    : (handle) => clearTimeout(handle);
  const wallNow = () => {
    if (window.performance && typeof window.performance.now === 'function') {
      return window.performance.now();
    }
    if (typeof performance !== 'undefined' && performance
        && typeof performance.now === 'function') {
      return performance.now();
    }
    return Date.now();
  };
  const callbacks = new Map();
  let intervalMs = 1000 / cfg.renderFps;
  // Let a setTimeout wake us just before the next render deadline and use the
  // native rAF only for the final alignment. One native frame at Xvfb's ~100Hz
  // cadence is 10ms; 12ms leaves one frame of margin without spinning every
  // native frame while waiting for a 30/20 fps deadline.
  const LEAD_MS = 12;
  // While an alternate game owns the shared stage, keep the queued Unity
  // callback dormant and check only at a low frequency for the pause release.
  const PAUSE_POLL_MS = 100;
  let nextHandle = 1;
  let nativeHandle = 0;
  let timerHandle = null;
  let timerKind = '';
  let nextRenderAt = Number.NEGATIVE_INFINITY;
  let lastTimestamp = Number.NaN;
  let pumpStartedAt = Number.NaN;
  let statsStartedAt = 0;
  let statsFrames = 0;
  window.__sorenRenderStats = {
    limitedToFps: cfg.renderFps,
    measuredFps: 0,
    lastFrameAt: 0,
  };

  const clearTimer = () => {
    if (timerHandle !== null) {
      clearTimerHandle(timerHandle);
      timerHandle = null;
    }
    timerKind = '';
  };

  const clearNative = () => {
    if (nativeHandle !== 0) {
      nativeCancelAnimationFrame(nativeHandle);
      nativeHandle = 0;
    }
  };

  const schedulePausePoll = () => {
    clearNative();
    if (callbacks.size === 0) return;
    if (timerKind === 'pause' && timerHandle !== null) return;
    clearTimer();
    timerKind = 'pause';
    timerHandle = setTimer(pausePoll, PAUSE_POLL_MS);
  };

  const pausePoll = () => {
    timerHandle = null;
    timerKind = '';
    if (callbacks.size === 0) return;
    if (window.__sorenRenderPaused) {
      schedulePausePoll();
      return;
    }
    // Discard the old deadline and resume the queued Unity callback on the
    // next native frame instead of making the game wait out an artificial
    // interval after an alternate-game pause.
    nextRenderAt = Number.NEGATIVE_INFINITY;
    lastTimestamp = Number.NaN;
    pumpStartedAt = Number.NaN;
    if (nativeHandle === 0 && callbacks.size > 0) {
      nativeHandle = nativeRequestAnimationFrame(pump);
    }
  };

  const scheduleNativePump = () => {
    if (callbacks.size === 0) return;
    if (window.__sorenRenderPaused) {
      schedulePausePoll();
      return;
    }
    if (nativeHandle !== 0 || timerHandle !== null) return;
    if (!Number.isFinite(nextRenderAt) || !Number.isFinite(lastTimestamp)) {
      nativeHandle = nativeRequestAnimationFrame(pump);
      return;
    }
    const elapsedMs = Number.isFinite(pumpStartedAt)
      ? Math.max(0, wallNow() - pumpStartedAt)
      : 0;
    const remainingMs = nextRenderAt - lastTimestamp - elapsedMs;
    if (remainingMs > LEAD_MS) {
      timerKind = 'frame';
      timerHandle = setTimer(() => {
        timerHandle = null;
        timerKind = '';
        if (callbacks.size === 0 || nativeHandle !== 0) return;
        if (window.__sorenRenderPaused) {
          schedulePausePoll();
          return;
        }
        nativeHandle = nativeRequestAnimationFrame(pump);
      }, Math.max(1, Math.floor(remainingMs - LEAD_MS)));
      return;
    }
    nativeHandle = nativeRequestAnimationFrame(pump);
  };

  const pump = (timestamp) => {
    nativeHandle = 0;
    lastTimestamp = timestamp;
    pumpStartedAt = wallNow();
    if (window.__sorenRenderPaused) {
      // Keep Unity's pending callback queued while an alternate game owns the
      // shared stream stage. Lifecycle freeze alone does not stop WebGL work
      // under Xvfb/SwiftShader.
      schedulePausePoll();
      if (callbacks.size === 0) {
        lastTimestamp = Number.NaN;
        pumpStartedAt = Number.NaN;
      }
      return;
    }
    if (!Number.isFinite(nextRenderAt)) nextRenderAt = timestamp;
    if (timestamp + 0.5 >= nextRenderAt) {
      // Advance the accumulated deadline instead of restarting the interval at
      // the native frame timestamp.  On Xvfb the native RAF cadence can be
      // close to 100 Hz; restarting at each accepted frame quantizes a 30 fps
      // limit to every fourth native frame (about 25 fps).  Deadline carry
      // alternates the available 30/40 ms slots and keeps the long-run rate at
      // 30 fps without dispatching catch-up callbacks after a stall.
      const intervalsElapsed = Math.max(
        1,
        Math.floor(Math.max(0, timestamp - nextRenderAt) / intervalMs) + 1,
      );
      nextRenderAt += intervalsElapsed * intervalMs;
      if (!statsStartedAt) statsStartedAt = timestamp;
      statsFrames += 1;
      const statsElapsed = timestamp - statsStartedAt;
      if (statsElapsed >= 1000) {
        window.__sorenRenderStats.measuredFps = Number((statsFrames * 1000 / statsElapsed).toFixed(1));
        statsStartedAt = timestamp;
        statsFrames = 0;
      }
      window.__sorenRenderStats.lastFrameAt = Date.now();
      const ready = [...callbacks.entries()];
      callbacks.clear();
      for (const [, callback] of ready) {
        try { callback(timestamp); } catch (error) { setTimeout(() => { throw error; }, 0); }
      }
    }
    if (callbacks.size > 0) {
      scheduleNativePump();
    } else {
      lastTimestamp = Number.NaN;
      pumpStartedAt = Number.NaN;
    }
  };
  window.requestAnimationFrame = (callback) => {
    const handle = nextHandle++;
    callbacks.set(handle, callback);
    scheduleNativePump();
    return handle;
  };
  window.cancelAnimationFrame = (handle) => {
    callbacks.delete(handle);
    if (callbacks.size === 0) {
      clearTimer();
      clearNative();
      lastTimestamp = Number.NaN;
      pumpStartedAt = Number.NaN;
    }
  };
  // yield 中の動的 FPS 切替口（ADR 0009 段階 3）。fps <= 0 / 未指定なら
  // 起動時の FPS へ復元する。期限キャリーは破棄して新しい周期を直近の
  // フレームから張り直す（切替直後の1フレームは即時に通るが、以後の
  // 長期レートは新しい intervalMs に収束する）。
  window.__sorenSetRenderFps = (fps) => {
    const numeric = typeof fps === 'number' ? fps : Number(fps);
    const target = (!Number.isFinite(numeric) || numeric <= 0) ? cfg.renderFps : numeric;
    intervalMs = 1000 / target;
    window.__sorenRenderStats.limitedToFps = target;
    nextRenderAt = Number.NEGATIVE_INFINITY;
    lastTimestamp = Number.NaN;
    pumpStartedAt = Number.NaN;
    return target;
  };
  window.__sorenRenderLimiterInstalled = true;
}

module.exports = {
  installAnimationFrameLimit,
};
