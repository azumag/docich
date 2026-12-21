// Presentation-only multi-timeframe strip for the PAPER dashboard (Issue #348).
// Shows the daily / 1-hour / 15-minute / 1-minute chart of the focus market
// with a simple Bollinger band, read from the read-only local endpoint. It
// never posts and never influences a trading decision.
(() => {
  "use strict";

  const POLL_MS = 10000;
  const PAD = { l: 2, r: 2, t: 3, b: 2 };
  const timeframes = new Map();

  function finite(value) {
    const n = Number(value);
    return Number.isFinite(n) ? n : null;
  }

  function fmtPct(value) {
    const n = finite(value);
    if (n === null) return "--";
    const sign = n > 0 ? "+" : "";
    return `${sign}${n.toFixed(2)}%`;
  }

  function trendClass(trend) {
    if (trend === "上昇") return "pos";
    if (trend === "下降") return "neg";
    return "muted";
  }

  function ensureStrip() {
    let strip = document.getElementById("tfstrip");
    if (strip) return strip;
    const wrap = document.getElementById("chartwrap");
    if (!wrap) return null;
    strip = document.createElement("div");
    strip.id = "tfstrip";
    const note = document.getElementById("chartnote");
    if (note) wrap.insertBefore(strip, note);
    else wrap.appendChild(strip);
    return strip;
  }

  function cellFor(strip, timeframe, label) {
    let cell = timeframes.get(timeframe);
    if (cell && cell.root && cell.root.isConnected) return cell;
    const root = document.createElement("div");
    root.className = "tf-cell";
    const head = document.createElement("div");
    head.className = "tf-head";
    const name = document.createElement("span");
    name.className = "tf-name";
    name.textContent = label;
    const change = document.createElement("span");
    change.className = "tf-change";
    head.appendChild(name);
    head.appendChild(change);
    const canvas = document.createElement("canvas");
    canvas.className = "tf-canvas";
    root.appendChild(head);
    root.appendChild(canvas);
    strip.appendChild(root);
    cell = { root, change, canvas, head };
    timeframes.set(timeframe, cell);
    return cell;
  }

  function drawMini(canvas, view, fills) {
    const bars = Array.isArray(view.bars) ? view.bars : [];
    const closes = bars.map((bar) => finite(bar.c)).filter((value) => value !== null);
    const candles = bars.map((bar) => ({
      t: finite(bar.t), o: finite(bar.o), h: finite(bar.h), l: finite(bar.l),
      c: finite(bar.c), closed: bar.closed !== false, gapBefore: bar.gap_before === true,
    }));
    const hasOhlc = candles.length >= 2 && candles.every((bar) =>
      bar.t !== null && bar.o !== null && bar.h !== null && bar.l !== null && bar.c !== null &&
      bar.h >= bar.l && bar.h >= Math.max(bar.o, bar.c) && bar.l <= Math.min(bar.o, bar.c));
    const values = hasOhlc ? candles.flatMap((bar) => [bar.h, bar.l]) : closes;
    const dpr = window.devicePixelRatio || 1;
    const W = Math.max(1, Math.floor(canvas.clientWidth || 122));
    const H = Math.max(1, Math.floor(canvas.clientHeight || 30));
    if (canvas.width !== W * dpr || canvas.height !== H * dpr) {
      canvas.width = W * dpr;
      canvas.height = H * dpr;
    }
    const g = canvas.getContext("2d");
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    g.clearRect(0, 0, W, H);
    if (values.length < 2) {
      g.fillStyle = "#6f86a8";
      g.font = "10px monospace";
      g.textAlign = "center";
      g.textBaseline = "middle";
      g.fillText("取得待ち", W / 2, H / 2);
      return;
    }
    const upper = finite(view.bb_upper);
    const lower = finite(view.bb_lower);
    let lo = Math.min(...values);
    let hi = Math.max(...values);
    if (upper !== null) hi = Math.max(hi, upper);
    if (lower !== null) lo = Math.min(lo, lower);
    if (!(hi > lo)) { hi = lo + 1; lo = Math.max(0, lo - 1); }
    const span = hi - lo;
    const plotW = W - PAD.l - PAD.r;
    const plotH = H - PAD.t - PAD.b;
    const minTime = hasOhlc ? candles[0].t : 0;
    const maxTime = hasOhlc ? candles[candles.length - 1].t : Math.max(1, closes.length - 1);
    const timeSpan = Math.max(1, maxTime - minTime);
    const x = (i) => hasOhlc
      ? PAD.l + (plotW * (candles[i].t - minTime)) / timeSpan
      : PAD.l + (plotW * i) / (closes.length - 1);
    const y = (value) => PAD.t + plotH - ((value - lo) / span) * plotH;

    if (upper !== null && lower !== null && upper > lower) {
      const count = hasOhlc ? candles.length : closes.length;
      g.beginPath();
      g.moveTo(x(0), y(upper));
      for (let i = 1; i < count; i++) g.lineTo(x(i), y(upper));
      for (let i = count - 1; i >= 0; i--) g.lineTo(x(i), y(lower));
      g.closePath();
      g.fillStyle = "rgba(56,189,248,0.12)";
      g.fill();
      g.strokeStyle = "rgba(56,189,248,0.35)";
      g.lineWidth = 1;
      g.beginPath();
      g.moveTo(x(0), y(upper));
      g.lineTo(x(count - 1), y(upper));
      g.moveTo(x(0), y(lower));
      g.lineTo(x(count - 1), y(lower));
      g.stroke();
    }

    if (hasOhlc) {
      const step = plotW / Math.max(1, candles.length);
      const bodyWidth = Math.max(1.2, Math.min(4.5, step * 0.62));
      candles.forEach((bar, index) => {
        const center = x(index);
        const rising = bar.c >= bar.o;
        const color = rising ? "#34d399" : "#fb7185";
        const openY = y(bar.o);
        const closeY = y(bar.c);
        g.strokeStyle = color;
        g.fillStyle = color;
        g.lineWidth = 1;
        g.beginPath();
        g.moveTo(center, y(bar.h));
        g.lineTo(center, y(bar.l));
        g.stroke();
        const top = Math.min(openY, closeY);
        const height = Math.max(1, Math.abs(closeY - openY));
        if (bar.closed) {
          g.fillRect(center - bodyWidth / 2, top, bodyWidth, height);
        } else {
          g.setLineDash([1, 1]);
          g.strokeRect(center - bodyWidth / 2, top, bodyWidth, height);
          g.setLineDash([]);
        }
        if (bar.gapBefore && index > 0) {
          g.fillStyle = "#fbbf24";
          g.fillRect(center - 0.5, PAD.t, 1, 2);
        }
      });
    } else {
      g.beginPath();
      for (let i = 0; i < closes.length; i++) {
        if (i === 0) g.moveTo(x(i), y(closes[i]));
        else g.lineTo(x(i), y(closes[i]));
      }
      g.strokeStyle = view.trend === "下降" ? "#fb7185" : "#34d399";
      g.lineWidth = 1.4;
      g.stroke();
      const lastX = x(closes.length - 1);
      const lastY = y(closes[closes.length - 1]);
      g.beginPath();
      g.arc(lastX, lastY, 2.4, 0, Math.PI * 2);
      g.fillStyle = "#e6edf7";
      g.fill();
    }

    if (Array.isArray(fills) && fills.length) drawMarks(g, view, fills, x, y);
  }

  function timeText(value) {
    const n = finite(value);
    return n === null ? "--" : new Date(n * 1000).toLocaleTimeString("ja-JP", {
      hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false,
    });
  }

  const SHORT_LABELS = {
    "日足": "日足",
    "1時間足": "1時間",
    "15分足": "15分",
    "5分足（公開OHLC）": "5分OHLC",
    "1分足": "1分",
    "5分足(戦略)": "5分戦略",
  };

  function shortLabel(label) {
    return SHORT_LABELS[label] || label;
  }

  function renderStrip(data) {
    if (!data || data.schema_version !== 1) return;
    const strip = ensureStrip();
    if (!strip) return;
    const views = Array.isArray(data.timeframes) ? data.timeframes : [];
    strip.classList.toggle("muted-note", data.available !== true && !views.length);
    if (!views.length) {
      strip.textContent = data.available === true ? "" : "時間足チャート取得待ち";
      return;
    }
    const symbolFills = focusFills().filter((f) => String(f.symbol) === String(data.symbol));
    for (const view of views) {
      if (!view || !view.timeframe) continue;
      const cell = cellFor(strip, String(view.timeframe), shortLabel(String(view.label || view.timeframe)));
      const available = view.available === true;
      cell.change.textContent = available
        ? (view.window_label ? view.window_label + " " : "") + (view.trend || "") + " " + fmtPct(view.range_change_pct)
        : "取得待ち";
      cell.change.className = `tf-change ${available ? trendClass(view.trend) : "muted"}`;
      const latest = symbolFills[0];
      const signal = latest ? signalText(latest.signal_context) : "";
      cell.root.title = available
        ? `${view.label}: ${view.bar_count || 0}本 ${view.bb_phrase || ""}` +
          " / 足開始 " + timeText(view.as_of) + " / 取得 " + timeText(view.fetched_at) +
          (view.window_label ? " / 対象 " + view.window_label : "") +
          (Array.isArray(view.bars) && view.bars.some((bar) => bar.gap_before === true) ? " / 欠測区間あり" : "") +
          (signal ? ` / 直近約定の根拠: ${signal}` : "") +
          (view.stale ? "（更新遅延）" : "")
        : `${view.label}: 公開データを取得できませんでした`;
      if (available) drawMini(cell.canvas, view, symbolFills);
    }
    renderStrategyCell(strip, data.strategy, symbolFills);
  }

  function renderStrategyCell(strip, strategy, symbolFills) {
    if (!strategy || !strategy.label) return;
    const cell = cellFor(strip, "strategy-" + String(strategy.timeframe || "5m"), shortLabel(String(strategy.label)));
    const available = strategy.available === true;
    cell.change.textContent = available ? fmtPct(strategy.momentum_pct) : "取得待ち";
    cell.change.className = `tf-change ${available ? trendClass(strategy.trend) : "muted"}`;
    const thresholds = strategy.thresholds || {};
    const th = thresholds.momentum_threshold_bps ? `勢い閾値${thresholds.momentum_threshold_bps}bps` : "";
    const z = thresholds.mean_reversion_z ? ` / z閾値${thresholds.mean_reversion_z}` : "";
    const signal = symbolFills[0] ? signalText(symbolFills[0].signal_context) : "";
    cell.root.title = available
      ? `${strategy.label}: ${strategy.bar_count || 0}本 ${strategy.bb_phrase || ""} ${th}${z}` +
        (signal ? ` / 直近約定の根拠: ${signal}` : "")
      : `${strategy.label}: 5分足キャッシュを取得できませんでした`;
    if (available) drawMini(cell.canvas, strategy, symbolFills);
  }

  function signalText(signal) {
    if (!signal || !Array.isArray(signal.conditions)) return "";
    const parts = [];
    for (const c of signal.conditions.slice(0, 2)) {
      if (!c) continue;
      const look = Number.isFinite(Number(c.lookback)) ? ` ${c.lookback}本` : "";
      const range = c.op === "between" && c.threshold_upper != null ? `${c.threshold}〜${c.threshold_upper}` : `${c.threshold}`;
      parts.push(`${c.feature} ${c.observed}${c.unit || ""} ${c.op || ""} ${range}${c.unit || ""}${look}`);
    }
    return parts.join(" / ");
  }

  function focusFills() {
    const lastData = window.render && window.render.lastData;
    const fills = lastData && Array.isArray(lastData.fills) ? lastData.fills : [];
    return fills.filter((f) => f && Number.isFinite(Number(f.filled_at)) && Number.isFinite(Number(f.price)));
  }

  function drawMarks(g, view, fills, x, y) {
    const bars = Array.isArray(view.bars) ? view.bars : [];
    if (!bars.length) return;
    for (const fill of fills) {
      const stamp = Number(fill.filled_at);
      let index = -1;
      for (let i = 0; i < bars.length; i++) {
        if (Number(bars[i].t) <= stamp) index = i;
        else break;
      }
      if (index < 0) continue;
      const px = Number(fill.price);
      if (!Number.isFinite(px)) continue;
      const cx = x(index);
      const cy = y(px);
      const buy = String(fill.side).toLowerCase() === "buy";
      g.beginPath();
      if (buy) {
        g.moveTo(cx, cy - 4);
        g.lineTo(cx - 3.5, cy + 2);
        g.lineTo(cx + 3.5, cy + 2);
      } else {
        g.moveTo(cx, cy + 4);
        g.lineTo(cx - 3.5, cy - 2);
        g.lineTo(cx + 3.5, cy - 2);
      }
      g.closePath();
      g.fillStyle = buy ? "#34d399" : "#fb7185";
      g.fill();
    }
  }

  let inFlight = false;

  async function pollTimeframes() {
    if (document.hidden) return;
    if (inFlight) return;
    inFlight = true;
    try {
      const res = await fetch("/api/trading/timeframes", { cache: "no-store" });
      if (res.ok) renderStrip(await res.json());
    } catch (e) {
      /* keep the last frame; the endpoint is local and read-only */
    } finally {
      inFlight = false;
    }
  }

  pollTimeframes();
  let timeframeTimer = setInterval(pollTimeframes, POLL_MS);
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) { if (timeframeTimer) { clearInterval(timeframeTimer); timeframeTimer = null; } }
    else { if (!timeframeTimer) { pollTimeframes(); timeframeTimer = setInterval(pollTimeframes, POLL_MS); } }
  });
})();
