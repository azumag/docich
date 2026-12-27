import assert from 'node:assert/strict';
import test from 'node:test';

import { installAnimationFrameLimit } from '../lib/browser_frame_limiter.cjs';


function fakeBrowserWindow() {
  let nextNativeHandle = 1;
  let nextTimerId = 1;
  let now = 0;
  const nativeCallbacks = new Map();
  const timers = new Map();
  let nativeRequestCount = 0;
  let nativeFrameCount = 0;
  const fakeWindow = {
    requestAnimationFrame(callback) {
      nativeRequestCount += 1;
      const handle = nextNativeHandle++;
      nativeCallbacks.set(handle, callback);
      return handle;
    },
    cancelAnimationFrame(handle) {
      nativeCallbacks.delete(handle);
    },
    setTimeout(callback, delay) {
      const id = nextTimerId++;
      const ms = Math.max(0, Number(delay) || 0);
      timers.set(id, { at: now + ms, callback });
      return id;
    },
    clearTimeout(handle) {
      timers.delete(handle);
    },
    performance: {
      now: () => now,
    },
  };
  function runDueTimers(limit) {
    for (;;) {
      let nextId = null;
      let nextTimer = null;
      for (const [id, timer] of timers) {
        if (timer.at > limit) continue;
        if (!nextTimer || timer.at < nextTimer.at || (timer.at === nextTimer.at && id < nextId)) {
          nextId = id;
          nextTimer = timer;
        }
      }
      if (!nextTimer) break;
      timers.delete(nextId);
      now = nextTimer.at;
      nextTimer.callback();
    }
  }
  return {
    fakeWindow,
    get nativeRequestCount() {
      return nativeRequestCount;
    },
    get nativeFrameCount() {
      return nativeFrameCount;
    },
    pendingNativeFrames: () => nativeCallbacks.size,
    pendingTimers: () => timers.size,
    advanceClock(ms) {
      now += Number(ms) || 0;
      return now;
    },
    runNativeFrame(timestamp) {
      runDueTimers(timestamp);
      now = Math.max(now, timestamp);
      const ready = [...nativeCallbacks.values()];
      nativeCallbacks.clear();
      if (ready.length > 0) nativeFrameCount += 1;
      for (const callback of ready) callback(timestamp);
    },
  };
}

function withFakeWindow(fn) {
  const savedWindow = globalThis.window;
  const browser = fakeBrowserWindow();
  globalThis.window = browser.fakeWindow;
  try {
    return fn(browser);
  } finally {
    if (savedWindow === undefined) delete globalThis.window;
    else globalThis.window = savedWindow;
  }
}


test('30fps limiter batches callbacks and releases the other native frames', () => {
  withFakeWindow((browser) => {
    installAnimationFrameLimit({ renderFps: 30 });
    const renderedAt = [];
    const loop = (timestamp) => {
      renderedAt.push(timestamp);
      if (timestamp < 1200) window.requestAnimationFrame(loop);
    };
    window.requestAnimationFrame(loop);

    for (let timestamp = 100; timestamp <= 1200; timestamp += 1000 / 60) {
      browser.runNativeFrame(timestamp);
    }

    assert.ok(renderedAt.length >= 31 && renderedAt.length <= 34, `frames=${renderedAt.length}`);
    for (let index = 1; index < renderedAt.length; index += 1) {
      assert.ok(renderedAt[index] - renderedAt[index - 1] >= 32.8);
    }
    assert.equal(window.__sorenRenderStats.limitedToFps, 30);
    assert.ok(window.__sorenRenderStats.measuredFps >= 29);
    assert.ok(window.__sorenRenderStats.measuredFps <= 31);
    assert.ok(browser.nativeRequestCount < browser.nativeFrameCount + 10);
  });
});

test('30fps limiter carries its deadline on a 100Hz Xvfb cadence while cutting native rAF requests', () => {
  withFakeWindow((browser) => {
    installAnimationFrameLimit({ renderFps: 30 });
    const renderedAt = [];
    const loop = (timestamp) => {
      renderedAt.push(timestamp);
      if (timestamp < 2200) window.requestAnimationFrame(loop);
    };
    window.requestAnimationFrame(loop);

    let nativeTicks = 0;
    for (let timestamp = 100; timestamp <= 2200; timestamp += 10) {
      browser.runNativeFrame(timestamp);
      nativeTicks += 1;
    }

    assert.ok(renderedAt.length >= 62 && renderedAt.length <= 65, `frames=${renderedAt.length}`);
    assert.equal(window.__sorenRenderStats.limitedToFps, 30);
    assert.ok(window.__sorenRenderStats.measuredFps >= 29);
    assert.ok(window.__sorenRenderStats.measuredFps <= 31);
    const legacyRequests = nativeTicks;
    const legacyWasted = Math.max(0, legacyRequests - renderedAt.length);
    assert.ok(browser.nativeRequestCount < nativeTicks * 0.75,
      `nativeRequests=${browser.nativeRequestCount} nativeTicks=${nativeTicks}`);
    assert.ok(browser.nativeRequestCount - renderedAt.length < legacyWasted * 0.6,
      `wasted=${browser.nativeRequestCount - renderedAt.length} legacyWasted=${legacyWasted}`);
  });
});

test('20fps limiter keeps 20fps on a 100Hz Xvfb cadence while cutting native rAF requests', () => {
  withFakeWindow((browser) => {
    installAnimationFrameLimit({ renderFps: 20 });
    const renderedAt = [];
    const loop = (timestamp) => {
      renderedAt.push(timestamp);
      if (timestamp < 4100) window.requestAnimationFrame(loop);
    };
    window.requestAnimationFrame(loop);

    let nativeTicks = 0;
    for (let timestamp = 100; timestamp <= 4100; timestamp += 10) {
      browser.runNativeFrame(timestamp);
      nativeTicks += 1;
    }

    assert.ok(renderedAt.length >= 79 && renderedAt.length <= 83, `frames=${renderedAt.length}`);
    for (let index = 1; index < renderedAt.length; index += 1) {
      assert.ok(renderedAt[index] - renderedAt[index - 1] >= 49.8,
        `interval=${renderedAt[index] - renderedAt[index - 1]}`);
    }
    assert.equal(window.__sorenRenderStats.limitedToFps, 20);
    assert.ok(window.__sorenRenderStats.measuredFps >= 19);
    assert.ok(window.__sorenRenderStats.measuredFps <= 21);
    const legacyWasted = Math.max(0, nativeTicks - renderedAt.length);
    assert.ok(browser.nativeRequestCount < nativeTicks * 0.55,
      `nativeRequests=${browser.nativeRequestCount} nativeTicks=${nativeTicks}`);
    assert.ok(browser.nativeRequestCount - renderedAt.length < legacyWasted * 0.4,
      `wasted=${browser.nativeRequestCount - renderedAt.length} legacyWasted=${legacyWasted}`);
  });
});

test('cancelling the last callback cancels the native frame too', () => {
  withFakeWindow((browser) => {
    installAnimationFrameLimit({ renderFps: 30 });
    const handle = window.requestAnimationFrame(() => assert.fail('cancelled callback ran'));
    assert.equal(browser.pendingNativeFrames(), 1);
    assert.equal(browser.pendingTimers(), 0);
    window.cancelAnimationFrame(handle);
    assert.equal(browser.pendingNativeFrames(), 0);
    assert.equal(browser.pendingTimers(), 0);
    const requestsBefore = browser.nativeRequestCount;
    browser.runNativeFrame(100);
    assert.equal(browser.nativeRequestCount, requestsBefore);
  });
});

test('cancelling the last callback clears a pending delay timer', () => {
  withFakeWindow((browser) => {
    installAnimationFrameLimit({ renderFps: 30 });
    let calls = 0;
    let handle = 0;
    const loop = () => {
      calls += 1;
      handle = window.requestAnimationFrame(loop);
    };
    handle = window.requestAnimationFrame(loop);
    browser.runNativeFrame(100);
    assert.equal(calls, 1);
    assert.equal(browser.pendingTimers(), 1);
    assert.equal(browser.pendingNativeFrames(), 0);

    window.cancelAnimationFrame(handle);
    assert.equal(browser.pendingTimers(), 0);
    assert.equal(browser.pendingNativeFrames(), 0);
    const requestsBefore = browser.nativeRequestCount;
    for (let timestamp = 110; timestamp <= 500; timestamp += 10) {
      browser.runNativeFrame(timestamp);
    }
    assert.equal(calls, 1);
    assert.equal(browser.nativeRequestCount, requestsBefore);

    browser.advanceClock(5000);
    browser.runNativeFrame(5600);
    window.requestAnimationFrame(() => {});
    assert.equal(browser.pendingTimers(), 0);
    assert.equal(browser.pendingNativeFrames(), 1);
  });
});

test('alternate-game pause parks native rAF and resumes queued callbacks', () => {
  withFakeWindow((browser) => {
    installAnimationFrameLimit({ renderFps: 30 });
    let calls = 0;
    const loop = () => {
      calls += 1;
      window.requestAnimationFrame(loop);
    };
    window.__sorenRenderPaused = true;
    window.requestAnimationFrame(loop);
    assert.equal(browser.pendingNativeFrames(), 0);
    assert.equal(browser.pendingTimers(), 1);
    const requestsWhilePaused = browser.nativeRequestCount;
    for (let timestamp = 100; timestamp <= 450; timestamp += 10) {
      browser.runNativeFrame(timestamp);
    }
    assert.equal(calls, 0);
    assert.equal(browser.nativeRequestCount, requestsWhilePaused);
    assert.equal(browser.pendingNativeFrames(), 0);

    window.__sorenRenderPaused = false;
    browser.runNativeFrame(500);
    assert.equal(calls, 1);
    assert.equal(browser.nativeRequestCount, requestsWhilePaused + 1);
  });
});

test('cancelling the last callback clears a pending pause poll timer', () => {
  withFakeWindow((browser) => {
    installAnimationFrameLimit({ renderFps: 30 });
    window.__sorenRenderPaused = true;
    const handle = window.requestAnimationFrame(() => assert.fail('cancelled callback ran'));
    assert.equal(browser.pendingNativeFrames(), 0);
    assert.equal(browser.pendingTimers(), 1);
    window.cancelAnimationFrame(handle);
    assert.equal(browser.pendingNativeFrames(), 0);
    assert.equal(browser.pendingTimers(), 0);
    const requestsBefore = browser.nativeRequestCount;
    for (let timestamp = 100; timestamp <= 300; timestamp += 10) {
      browser.runNativeFrame(timestamp);
    }
    assert.equal(browser.nativeRequestCount, requestsBefore);
  });
});

test('pause set during an active loop stops native rAF until resume', () => {
  withFakeWindow((browser) => {
    installAnimationFrameLimit({ renderFps: 30 });
    let calls = 0;
    const loop = () => {
      calls += 1;
      window.requestAnimationFrame(loop);
    };
    window.requestAnimationFrame(loop);
    browser.runNativeFrame(100);
    assert.equal(calls, 1);
    assert.equal(browser.pendingTimers(), 1);

    window.__sorenRenderPaused = true;
    const requestsBefore = browser.nativeRequestCount;
    for (let timestamp = 110; timestamp <= 300; timestamp += 10) {
      browser.runNativeFrame(timestamp);
    }
    assert.equal(calls, 1);
    assert.equal(browser.nativeRequestCount, requestsBefore);
    assert.equal(browser.pendingNativeFrames(), 0);

    window.__sorenRenderPaused = false;
    browser.runNativeFrame(330);
    assert.equal(calls, 2);
  });
});

test('resuming after a stall dispatches one frame without a catch-up burst', () => {
  withFakeWindow((browser) => {
    installAnimationFrameLimit({ renderFps: 30 });
    let calls = 0;
    const loop = () => {
      calls += 1;
      window.requestAnimationFrame(loop);
    };
    window.requestAnimationFrame(loop);
    for (let timestamp = 100; timestamp <= 1000; timestamp += 10) {
      browser.runNativeFrame(timestamp);
    }
    const beforeStall = calls;
    browser.runNativeFrame(2000);
    assert.equal(calls - beforeStall, 1);
    for (let timestamp = 2010; timestamp <= 2100; timestamp += 10) {
      const before = calls;
      browser.runNativeFrame(timestamp);
      assert.ok(calls - before <= 1);
    }
    assert.ok(calls - beforeStall <= 5);
  });
});

test('20fps limiter subtracts heavy synchronous callback work from the timer wait', () => {
  withFakeWindow((browser) => {
    installAnimationFrameLimit({ renderFps: 20 });
    const renderedAt = [];
    const loop = (timestamp) => {
      renderedAt.push(timestamp);
      browser.advanceClock(20);
      if (timestamp < 4100) window.requestAnimationFrame(loop);
    };
    window.requestAnimationFrame(loop);

    let nativeTicks = 0;
    for (let timestamp = 100; timestamp <= 4100; timestamp += 10) {
      browser.runNativeFrame(timestamp);
      nativeTicks += 1;
    }

    assert.ok(renderedAt.length >= 79 && renderedAt.length <= 83, `frames=${renderedAt.length}`);
    assert.ok(window.__sorenRenderStats.measuredFps >= 19);
    assert.ok(window.__sorenRenderStats.measuredFps <= 21);
    const legacyWasted = Math.max(0, nativeTicks - renderedAt.length);
    assert.ok(browser.nativeRequestCount < nativeTicks * 0.55,
      `nativeRequests=${browser.nativeRequestCount} nativeTicks=${nativeTicks}`);
    assert.ok(browser.nativeRequestCount - renderedAt.length < legacyWasted * 0.4,
      `wasted=${browser.nativeRequestCount - renderedAt.length} legacyWasted=${legacyWasted}`);
  });
});

test('20fps limiter schedules the next native rAF directly when callback work reaches the lead margin', () => {
  withFakeWindow((browser) => {
    installAnimationFrameLimit({ renderFps: 20 });
    const renderedAt = [];
    const loop = (timestamp) => {
      renderedAt.push(timestamp);
      browser.advanceClock(42);
      if (timestamp < 110) window.requestAnimationFrame(loop);
    };
    window.requestAnimationFrame(loop);

    browser.runNativeFrame(100);

    assert.deepEqual(renderedAt, [100]);
    assert.equal(browser.pendingTimers(), 0);
    assert.equal(browser.pendingNativeFrames(), 1);
  });
});

test('idle callbacks reset timestamp state so the next request does not wait for an old deadline', () => {
  withFakeWindow((browser) => {
    installAnimationFrameLimit({ renderFps: 20 });
    let calls = 0;
    window.requestAnimationFrame(() => {
      calls += 1;
    });
    browser.runNativeFrame(100);
    assert.equal(calls, 1);
    assert.equal(browser.pendingTimers(), 0);
    assert.equal(browser.pendingNativeFrames(), 0);

    browser.advanceClock(5000);
    browser.runNativeFrame(5100);
    window.requestAnimationFrame(() => {
      calls += 1;
    });
    assert.equal(browser.pendingTimers(), 0);
    assert.equal(browser.pendingNativeFrames(), 1);
  });
});

test('dynamic fps switch: __sorenSetRenderFps lowers and restores the render rate', () => {
  withFakeWindow((browser) => {
    installAnimationFrameLimit({ renderFps: 20 });
    assert.equal(typeof window.__sorenSetRenderFps, 'function');

    const renderedAt = [];
    const loop = (timestamp) => {
      renderedAt.push(timestamp);
      if (timestamp < 3000) window.requestAnimationFrame(loop);
    };
    window.requestAnimationFrame(loop);

    // 起動時 20fps で 1 秒回す
    for (let t = 100; t <= 1100; t += 1000 / 60) browser.runNativeFrame(t);
    const startupCount = renderedAt.length;
    assert.ok(startupCount >= 16 && startupCount <= 24, `startup 20fps frames=${startupCount}`);
    assert.equal(window.__sorenRenderStats.limitedToFps, 20);

    // yield 移行: 5fps へ落とすと interval が 200ms になり stats が追従する
    const lowered = window.__sorenSetRenderFps(5);
    assert.equal(lowered, 5);
    assert.equal(window.__sorenRenderStats.limitedToFps, 5);
    const beforeYield = renderedAt.length;
    for (let t = 1160; t <= 2160; t += 1000 / 60) browser.runNativeFrame(t);
    const yieldCount = renderedAt.length - beforeYield;
    // 1 秒で 5 枚前後（期限リセット直後の1枚分の誤差を許容）
    assert.ok(yieldCount >= 4 && yieldCount <= 7, `yield 5fps frames=${yieldCount}`);
    for (let i = renderedAt.length - yieldCount + 1; i < renderedAt.length; i += 1) {
      assert.ok(renderedAt[i] - renderedAt[i - 1] >= 190,
        `5fps interval >= 190ms: ${renderedAt[i] - renderedAt[i - 1]}`);
    }

    // フル画面復帰: 0 で起動時 20fps へ戻る（ペア管理の restore 側）
    const restored = window.__sorenSetRenderFps(0);
    assert.equal(restored, 20);
    assert.equal(window.__sorenRenderStats.limitedToFps, 20);
    const beforeRestore = renderedAt.length;
    for (let t = 2220; t <= 3220; t += 1000 / 60) browser.runNativeFrame(t);
    const restoreCount = renderedAt.length - beforeRestore;
    assert.ok(restoreCount >= 15 && restoreCount <= 25, `restored 20fps frames=${restoreCount}`);
  });
});

test('dynamic fps switch rejects invalid values by restoring startup fps', () => {
  withFakeWindow((browser) => {
    installAnimationFrameLimit({ renderFps: 30 });
    window.__sorenSetRenderFps(8);
    assert.equal(window.__sorenRenderStats.limitedToFps, 8);
    // 負・undefined は起動時 FPS へ復元（fail-closed: 低速のまま残さない）
    assert.equal(window.__sorenSetRenderFps(-3), 30);
    assert.equal(window.__sorenSetRenderFps(undefined), 30);
    assert.equal(window.__sorenSetRenderFps('abc'), 30);
    assert.equal(window.__sorenSetRenderFps(Infinity), 30);
    assert.equal(window.__sorenSetRenderFps(Number.NaN), 30);
    assert.equal(window.__sorenRenderStats.limitedToFps, 30);
    assert.equal(window.__sorenSetRenderFps('8'), 8);
  });
});
