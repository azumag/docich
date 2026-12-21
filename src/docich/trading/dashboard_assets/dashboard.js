"use strict";
// PAPER dashboard client (Issue #198). Read-only: it only GETs
// allowlisted local dashboard endpoints and draws. No posting, no trading.
const $ = (id) => document.getElementById(id);
const PAD = { l: 58, r: 10, t: 10, b: 22 };

function jst(epoch) {
  if (epoch === null || epoch === undefined || !isFinite(epoch)) return "--:--:--";
  const d = new Date(epoch * 1000);
  return d.toLocaleTimeString("ja-JP", { hour12: false, timeZone: "Asia/Tokyo" });
}
function fmtNum(v) {
  if (v === null || v === undefined || !isFinite(v)) return "-";
  const abs = Math.abs(v);
  return Number(v).toLocaleString("ja-JP", { maximumFractionDigits: abs >= 100 ? 0 : 6 });
}
function maybeNumber(v) {
  if (v === null || v === undefined || v === "") return null;
  const n = Number(v);
  return isFinite(n) ? n : null;
}
function fmtMoney(v, signed = false) {
  const n = maybeNumber(v);
  if (n === null) return "-";
  const sign = signed && n > 0 ? "+" : "";
  return `${sign}${n.toLocaleString("ja-JP", { maximumFractionDigits: 0 })}円`;
}
function pnlClass(v) {
  const n = maybeNumber(v);
  if (n === null || n === 0) return "";
  return n > 0 ? "pos" : "neg";
}
function setPnl(id, value, fallback = "-") {
  const el = $(id);
  const n = maybeNumber(value);
  if (n === null) {
    el.textContent = fallback;
    el.className = "v muted";
    return;
  }
  el.textContent = fmtMoney(n, true);
  el.className = `v ${pnlClass(n)}`.trim();
}
function renderBenchmark(perf, liveMode = false) {
  const target = $("benchmark");
  const sub = $("benchmark-sub");
  const benchmark = perf && perf.theoretical_benchmark;
  if (liveMode) {
    target.textContent = "LIVE対象外";
    target.className = "v muted";
    sub.textContent = "PAPER理論値は表示しません";
    return;
  }
  if (!target || !sub || !benchmark || !["ready", "partial"].includes(String(benchmark.status))) {
    if (target) {
      target.textContent = "比較待ち";
      target.className = "v muted";
    }
    if (sub) sub.textContent = "5分足履歴待ち";
    return;
  }
  const actual = maybeNumber(benchmark.actual_interval_realized_pnl_jpy);
  const theoretical = maybeNumber(benchmark.theoretical_pnl_jpy);
  if (theoretical === null) {
    target.textContent = "比較待ち";
    target.className = "v muted";
    sub.textContent = "理論値を算出できません";
    return;
  }
  target.textContent = `${actual === null ? "-" : fmtMoney(actual, true)} / ${fmtMoney(theoretical, true)}`;
  target.className = `v ${pnlClass(actual)}`.trim();
  const rate = maybeNumber(benchmark.capture_rate_pct);
  const rateText = rate === null ? "捕捉率 -" : `捕捉率 ${fmtNum(rate)}%`;
  const scope = benchmark.status === "partial" ? "暫定" : "観測済み";
  sub.textContent = `${rateText}・${scope}・${benchmark.best_symbol || "銘柄不明"}`;
}
function renderPriorComparison(data) {
  const target = $("priorcomp");
  const sub = $("priorcomp-sub");
  if (!target || !sub) return;
  const cmp = data && data.prior_comparison;
  const reasons = {
    session_unavailable: "セッション未特定", current_missing: "今回データなし",
    prior_missing: "前回データなし", model_mismatch: "評価/手数料モデル不一致",
    missing_metrics: "損益データ不足",
  };
  if (!cmp || cmp.status !== "ready") {
    target.textContent = "比較不可";
    target.className = "v muted";
    sub.textContent = reasons[String(cmp && cmp.reason)] || "前回データなし";
    return;
  }
  const delta = cmp.delta || {};
  const pnl = maybeNumber(delta.cumulative_pnl_jpy);
  const equity = maybeNumber(delta.equity_jpy);
  target.textContent = pnl === null ? "比較不可" : fmtMoney(pnl, true);
  target.className = `v ${pnlClass(pnl)}`.trim();
  sub.textContent = equity === null ? "前回セッション比" : `純資産 ${fmtMoney(equity, true)}`;
  const cur = cmp.current_session || {}, prior = cmp.prior_session || {};
  target.title = `前回セッション比較（同一評価/手数料モデルのみ）\n` +
    `今回累積損益 ${(cur.metrics || {}).cumulative_pnl_jpy || "-"}円 / ` +
    `前回累積損益 ${(prior.metrics || {}).cumulative_pnl_jpy || "-"}円\n` +
    `実現損益差 ${delta.realized_total_jpy || "-"}円 / 含み損益差 ${delta.unrealized_pnl_jpy || "-"}円`;
}

function renderArbitrageProbe(data) {
  const target = $("arbprobe");
  const sub = $("arbprobe-sub");
  if (!target || !sub) return;
  const probe = data && data.arbitrage_probe;
  if (data && data.mode === "live") {
    const perf = data.performance || {};
    const trips = ((data.decision || {}).safety_trips || []).length;
    const roundTrips = Number(perf.round_trips ?? 0);
    const wins = Number(perf.wins ?? 0);
    target.textContent = trips ? "安全停止中" : `往復 ${wins}/${roundTrips}`;
    target.className = `v ${trips ? "warn" : "pos"}`;
    sub.textContent = trips ? "新規買い停止" : "LIVE実績";
    target.title = "LIVEの往復勝率と安全装置状態";
    sub.title = target.title;
    return;
  }
  if (!probe || !["complete", "failed"].includes(String(probe.status))) {
    target.textContent = "観測待ち";
    target.className = "v muted";
    sub.textContent = "口座損益に非加算";
    return;
  }
  const edge = maybeNumber(probe.net_edge_bps);
  const complete = probe.status === "complete";
  target.textContent = complete
    ? `成立 ${edge === null ? "" : (edge > 0 ? "+" : "") + edge.toFixed(1) + "bps"}`
    : "不成立";
  target.className = `v ${complete ? "pos" : "warn"}`;
  const principal = fmtMoney(probe.assumed_principal);
  sub.textContent = complete
    ? `${principal}・費+板込`
    : `失敗:${probe.failed_leg_symbol || "-"}`;
  const legs = Array.isArray(probe.legs) ? probe.legs : [];
  const legText = legs.map((leg, index) =>
    `${index + 1}. ${leg.symbol} ${leg.side} ${leg.input_amount}->${leg.output_amount} ` +
    `板${leg.levels_used}段 fee(base/quote)=${leg.fee_paid_base}/${leg.fee_paid_quote}`
  ).join("\n");
  target.title = `独立裁定試算（口座損益・含み損益・純資産へ加算しない）\n` +
    `経路 ${probe.route_label || probe.route_id || "-"}\n` +
    `仮定元本 ${probe.assumed_principal || "-"}${probe.start_asset || ""} / ` +
    `最終 ${probe.final_amount || "-"} / ${probe.cost_model || "費用・板厚込み"}\n` +
    (complete ? `成立 edge ${probe.net_edge_bps || "-"}bps` : `不成立 失敗脚 ${probe.failed_leg_symbol || "-"} ${probe.failure_reason || ""}`) +
    (legText ? `\n${legText}` : "");
  sub.title = target.title;
}

function esc(v) {
  return String(v ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}
function ageLabel(epoch) {
  const n = maybeNumber(epoch);
  if (n === null) return "";
  const sec = Math.max(0, Math.floor(Date.now() / 1000 - n));
  return sec < 60 ? `${sec}s前` : `${Math.floor(sec / 60)}m前`;
}

function liveForChart(chart, live) {
  if (!live || live.available !== true || !chart || live.symbol !== chart.symbol) return null;
  return maybeNumber(live.ticker && live.ticker.last);
}

function drawChart(chart, live) {
  const c = $("chart");
  const dpr = window.devicePixelRatio || 1;
  const W = Math.max(1, Math.floor(c.clientWidth || 524));
  const H = Math.max(1, Math.floor(c.clientHeight || 330));
  if (c.width !== W * dpr || c.height !== H * dpr) {
    c.width = W * dpr; c.height = H * dpr;
  }
  const g = c.getContext("2d");
  g.setTransform(dpr, 0, 0, dpr, 0, 0);
  g.clearRect(0, 0, W, H);

  const stored = (chart && Array.isArray(chart.closes)) ? chart.closes.filter((v) => isFinite(v)) : [];
  const liveLast = liveForChart(chart, live);
  const series = liveLast === null ? stored.slice() : [...stored, liveLast];
  const hasLive = liveLast !== null;
  const plotW = W - PAD.l - PAD.r, plotH = H - PAD.t - PAD.b;

  g.strokeStyle = "#22335a"; g.lineWidth = 1;
  g.strokeRect(PAD.l, PAD.t, plotW, plotH);
  g.font = "11px monospace"; g.textBaseline = "middle";
  if (series.length < 2) {
    g.fillStyle = "#6f86a8"; g.textAlign = "center";
    g.fillText("終値チャート取得待ち", PAD.l + plotW / 2, PAD.t + plotH / 2);
    return;
  }
  let lo = Math.min(...series), hi = Math.max(...series);
  if (hi <= lo) { hi = lo + 1; lo = lo - 1; }
  const span = hi - lo;
  const x = (i) => PAD.l + (plotW * i) / (series.length - 1);
  const y = (v) => PAD.t + plotH - ((v - lo) / span) * plotH;

  g.textAlign = "right"; g.textBaseline = "middle";
  for (let r = 0; r <= 4; r++) {
    const value = hi - (span * r) / 4;
    const yy = PAD.t + (plotH * r) / 4;
    g.strokeStyle = r === 4 ? "#22335a" : "#182642";
    g.beginPath(); g.moveTo(PAD.l, yy); g.lineTo(PAD.l + plotW, yy); g.stroke();
    g.fillStyle = "#7f96ba"; g.fillText(fmtNum(value), PAD.l - 6, yy);
  }

  const grad = g.createLinearGradient(0, PAD.t, 0, PAD.t + plotH);
  grad.addColorStop(0, "rgba(56,189,248,0.38)");
  grad.addColorStop(1, "rgba(56,189,248,0.02)");
  g.beginPath();
  g.moveTo(x(0), y(series[0]));
  for (let i = 1; i < series.length; i++) g.lineTo(x(i), y(series[i]));
  g.lineTo(x(series.length - 1), PAD.t + plotH);
  g.lineTo(x(0), PAD.t + plotH);
  g.closePath(); g.fillStyle = grad; g.fill();

  g.beginPath();
  g.moveTo(x(0), y(series[0]));
  for (let i = 1; i < series.length; i++) g.lineTo(x(i), y(series[i]));
  g.strokeStyle = "#38bdf8"; g.lineWidth = 2; g.stroke();

  const lx = x(series.length - 1), ly = y(series[series.length - 1]);
  g.beginPath(); g.arc(lx, ly, hasLive ? 4.5 : 3.5, 0, Math.PI * 2);
  g.fillStyle = hasLive ? "#67e8f9" : "#e6edf7"; g.fill();
  g.textAlign = "left"; g.fillStyle = hasLive ? "#67e8f9" : "#e6edf7";
  const latestLabel = hasLive ? `${fmtNum(series[series.length - 1])} LIVE` : fmtNum(series[series.length - 1]);
  g.fillText(latestLabel, Math.min(lx + 6, W - 100), ly - 10);

  g.textAlign = "center"; g.fillStyle = "#7f96ba";
  g.fillText(hasLive ? `${stored.length}本 + LIVE` : `${stored.length}本`, PAD.l + plotW / 2, H - 8);
}

function signalText(signal, compact) {
  if (!signal || !Array.isArray(signal.conditions)) return "";
  const names = { return_bps: "勢い", zscore: "z", pnl_bps: "損益", hold_minutes: "保有" };
  return signal.conditions.slice(0, 2).map((c) => {
    if (!c) return "";
    const feature = compact ? (names[c.feature] || c.feature) : c.feature;
    const look = !compact && Number.isFinite(Number(c.lookback)) ? ` ${c.lookback}本` : "";
    const range = c.op === "between" && c.threshold_upper != null ? `${c.threshold}〜${c.threshold_upper}` : `${c.threshold}`;
    return `${feature} ${c.observed}${c.unit || ""} ${c.op || ""} ${range}${c.unit || ""}${look}`;
  }).filter(Boolean).join(compact ? " " : " / ");
}

function renderPaperFill(data) {
  const fills = data && Array.isArray(data.fills) ? data.fills : [];
  const f = fills[0];
  if (!f) {
    $("paperfill").textContent = data && data.mode === "live" ? "実約定なし" : "模擬約定なし";
    return;
  }
  const side = String(f.side).toLowerCase() === "sell" ? "売" : "買";
  const rp = maybeNumber(f.realized_pnl_jpy);
  const pnl = String(f.side).toLowerCase() === "sell" && rp !== null
    ? ` 損益${rp > 0 ? "+" : ""}${fmtMoney(rp)}` : "";
  const reason = signalText(f.signal_context, true);
  $("paperfill").textContent =
    `${f.symbol} ${side} ${f.amount}@${f.price}${pnl}` + (reason ? ` 根拠:${reason}` : "");
  $("paperfill").title = reason ? `発注根拠: ${signalText(f.signal_context)}` : "";
}

const REASON_LABELS = {
  momentum_breakout: "モメンタム",
  mean_reversion_discount: "逆張り",
  take_profit: "利確",
  stop_loss: "損切",
  max_hold: "時間切れ",
};

function reasonLabel(code) {
  return REASON_LABELS[String(code)] || String(code || "");
}

function renderPaperFills(data) {
  const fills = data && Array.isArray(data.fills) ? data.fills : [];
  $("paperfills").innerHTML = fills.length
    ? fills.slice(0, 3).map((f) => {
        const side = String(f.side).toLowerCase();
        const sideLabel = side === "buy" ? "買" : "売";
        const klass = side === "buy" ? "pos" : "neg";
        const rp = maybeNumber(f.realized_pnl_jpy);
        const meta = rp === null ? "" : `${rp > 0 ? "+" : ""}${fmtMoney(rp)}`;
        return `<div class="row" title="${esc(signalText(f.signal_context))}">` +
          `<span>${esc(jst(f.filled_at))}</span><span class="${klass}">${sideLabel}</span>` +
          `<span class="main">${esc(f.symbol)} ${esc(f.amount)}@${esc(fmtNum(f.price))}</span>` +
          `<span class="meta ${pnlClass(rp)}">${esc(meta)}</span></div>`;
      }).join("")
    : `<div class="muted">約定なし</div>`;
}

function renderOrders(data) {
  const orders = data && Array.isArray(data.orders) ? data.orders : [];
  $("orders").innerHTML = orders.length
    ? orders.slice(0, 4).map((o) => {
        const side = String(o.side).toLowerCase();
        const sideLabel = side === "buy" ? "買" : "売";
        const klass = side === "buy" ? "pos" : "neg";
        return `<div class="row" title="${esc(o.reason_code)}"><span>${esc(jst(o.created_at))}</span>` +
          `<span class="${klass}">${sideLabel}</span>` +
          `<span class="main">${esc(o.symbol)} ${esc(o.amount)}@${esc(fmtNum(o.price))}</span>` +
          `<span class="meta">${esc(reasonLabel(o.reason_code))}</span></div>`;
      }).join("")
    : `<div class="muted">発注なし</div>`;
}

function render(data) {
  if (!data || data.schema_version !== 1) return;
  render.lastData = data;
  const liveMode = data.mode === "live";
  const app = $("app");
  if (app) app.dataset.mode = liveMode ? "live" : "paper";
  document.body.dataset.mode = liveMode ? "live" : "paper";
  const modeBadge = $("mode-badge");
  if (modeBadge) modeBadge.textContent = liveMode ? "LIVE / 実取引" : "PAPER / 模擬";
  const fillTag = $("fills-mode-tag");
  if (fillTag) fillTag.textContent = liveMode ? "LIVE" : "PAPER";
  const freeTag = $("free-mode-tag");
  if (freeTag) freeTag.textContent = liveMode ? "LIVE連携" : "独立PAPER";
  const benchmarkLabel = $("benchmark-label");
  if (benchmarkLabel) benchmarkLabel.textContent = liveMode ? "区間実績 / 理論値" : "区間実績 / 理論値";
  const arbLabel = $("arb-label");
  if (arbLabel) arbLabel.innerHTML = liveMode ? "LIVE安全/往復" : '裁定試算 <span class="tiny">独立</span>';
  const h = data.header || {}, p = data.portfolio || {}, perf = data.performance || {};
  const ch = data.chart || {}, dec = data.decision || {};
  $("title").textContent = h.title || (liveMode ? "暗号通貨コーナー実取引結果" : "暗号通貨コーナー");
  $("clock").textContent = jst(h.generated_at || (Date.now() / 1000)) + " JST";
  $("state").textContent = "状態:" + (h.worker_state || "unknown") + " #" + (h.snapshot_seq ?? "?");
  const age = h.data_age_sec;
  $("remaining").textContent = (age === null || age === undefined) ? "" : `データ齢 ${age}s`;
  $("remaining").className = (age !== null && age > 180) ? "neg" : "";
  $("funding").textContent = `資金 ${fmtMoney(p.capital_jpy)} / 投入 ${fmtMoney(p.deployed_jpy)}`;

  $("equity").textContent = perf.equity_jpy === null || perf.equity_jpy === undefined
    ? "評価待ち" : fmtMoney(perf.equity_jpy);
  $("equity").className = perf.equity_jpy === null || perf.equity_jpy === undefined ? "v muted" : "v";
  setPnl("totalpnl", perf.cumulative_pnl_jpy, "価格不足");
  setPnl("todaypnl", perf.interval_realized_pnl_jpy, "-");
  renderBenchmark(perf, liveMode);
  renderPriorComparison(data);
  renderArbitrageProbe(data);
  setPnl("unrealized", perf.unrealized_pnl_jpy, "価格不足");
  $("positions").textContent = `${p.position_count ?? 0} 銘柄`;
  $("fresh").textContent = `${p.fresh_markets ?? 0}/${p.total_markets ?? 0}`;

  $("focus").textContent = "注目: " + (ch.symbol || "（観測待ち）");
  const liveLast = liveForChart(ch, render.liveData);
  $("range").textContent = ch.count
    ? `5分足${ch.count}本${liveLast === null ? "" : " + LIVE"}`
    : (liveLast === null ? "" : "LIVE");
  $("decision").innerHTML = `<div>候補</div><div>${dec.candidate_count ?? 0}件</div>` +
    ((dec.reasons || []).length
      ? (dec.reasons || []).slice(0, 2).map((r) => `<div class="muted">主因</div><div>${esc(r.label)}</div>`).join("")
      : `<div class="muted">判断</div><div>条件未達・様子見</div>`);

  $("skipped").innerHTML = (dec.skipped || []).length
    ? (dec.skipped || []).slice(0, 6).map((r) => {
        const who = r.symbol ? `${r.symbol} ${r.side_label || "取引"}` : "取引";
        return `<div class="row"><span class="muted">${esc(who)}</span> ${esc(r.label)}</div>`;
      }).join("")
    : `<div class="muted">見送り理由なし</div>`;

  const positionCount = Number(p.position_count ?? 0);
  const shown = Number(p.displayed_position_count ?? (p.positions || []).length);
  $("holdingnote").textContent = positionCount > shown ? `（${positionCount}銘柄中 上位${shown}）` : "";
  $("holdings").innerHTML = (p.positions || []).length
    ? (p.positions || []).map((x) => {
        const value = x.market_value_jpy === null || x.market_value_jpy === undefined ? "評価待ち" : fmtMoney(x.market_value_jpy);
        const pnl = maybeNumber(x.unrealized_pnl_jpy);
        const pnlText = pnl === null ? "" : ` ${pnl > 0 ? "+" : ""}${fmtMoney(pnl)}`;
        return `<div class="holding"><span class="symbol">${esc(x.symbol)}</span><span class="holding-meta ${pnlClass(pnl)}">${esc(value + pnlText)}</span></div>`;
      }).join("")
    : `<div class="muted">なし（未保有は正常）</div>`;

  renderPaperFill(data);
  renderPaperFills(data);
  renderOrders(data);
  $("disclaimer").textContent = data.disclaimer || "";
  drawChart(ch, render.liveData);
}
render.lastData = null;
render.liveData = null;

function renderLive(data) {
  if (!data || data.schema_version !== 1) return;
  render.liveData = data;
  const available = data.available === true;
  const ticker = data.ticker || {};
  const last = maybeNumber(ticker.last);
  const bid = maybeNumber(ticker.bid);
  const ask = maybeNumber(ticker.ask);
  if (available && last !== null) {
    $("livequote").textContent = `現在 ${fmtNum(last)}  B ${fmtNum(bid)}  A ${fmtNum(ask)}`;
    $("livequote").className = "livequote";
  } else {
    $("livequote").textContent = "現在値 取得待ち";
    $("livequote").className = "livequote muted";
  }
  $("liveage").textContent = data.stale ? "更新遅延" : ageLabel(data.fetched_at);
  const trades = available && Array.isArray(data.trades) ? data.trades : [];
  $("tape").innerHTML = trades.length
    ? trades.slice(0, 5).map((t) => {
        const side = String(t.side).toLowerCase();
        const sideLabel = side === "buy" ? "買" : side === "sell" ? "売" : "-";
        const klass = side === "buy" ? "pos" : side === "sell" ? "neg" : "muted";
        return `<div class="row"><span>${esc(jst(t.timestamp))}</span><span class="${klass}">${sideLabel}</span>` +
          `<span class="price">${esc(fmtNum(t.price))}</span><span class="amount">${esc(fmtNum(t.amount))}</span></div>`;
      }).join("")
    : `<div class="muted">市場約定を取得待ち</div>`;
  const liveMode = render.lastData && render.lastData.mode === "live";
  $("chartnote").textContent = available
    ? "5分足保存値 + bitbank公開現在値（表示専用・約2秒更新）。売買判断周期は変更しません。"
    : (liveMode ? "5分足の保存済み終値。LIVE台帳と公開価格から損益計算。"
                : "5分足の保存済み終値。PAPER台帳と公開価格から損益計算。");
  if (render.lastData) {
    const ch = render.lastData.chart || {};
    $("range").textContent = ch.count
      ? `5分足${ch.count}本${liveForChart(ch, data) === null ? "" : " + LIVE"}`
      : (liveForChart(ch, data) === null ? "" : "LIVE");
    drawChart(ch, data);
  }
}

// Visibility-aware presentation polling. Trading decision/risk/fill paths are
// untouched: this only gates browser-side read-only refreshes and pauses them
// while the tab is hidden, matching the #970 Web UI polling guidance. In-flight
// requests are deduplicated so a slow response never stacks fetches.
let dashboardPollInFlight = false;
let livePollInFlight = false;

async function poll() {
  if (document.hidden) return;
  if (dashboardPollInFlight) return;
  dashboardPollInFlight = true;
  try {
    const res = await fetch("/api/trading/dashboard", { cache: "no-store" });
    if (res.ok) render(await res.json());
  } catch (e) { /* keep the last frame; the server is local and read-only */ } finally {
    dashboardPollInFlight = false;
  }
}

async function pollLive() {
  if (document.hidden) return;
  if (livePollInFlight) return;
  livePollInFlight = true;
  try {
    const res = await fetch("/api/trading/live", { cache: "no-store" });
    if (res.ok) renderLive(await res.json());
  } catch (e) { /* preserve last live frame */ } finally {
    livePollInFlight = false;
  }
}

let dashboardTimer = null;
let liveTimer = null;
function startPolling() {
  if (dashboardTimer) return;
  if (!document.hidden) { poll(); pollLive(); }
  dashboardTimer = setInterval(poll, 2000);
  liveTimer = setInterval(pollLive, 1000);
}
function stopPolling() {
  if (dashboardTimer) { clearInterval(dashboardTimer); dashboardTimer = null; }
  if (liveTimer) { clearInterval(liveTimer); liveTimer = null; }
}
document.addEventListener("visibilitychange", () => {
  if (document.hidden) stopPolling();
  else startPolling();
});
startPolling();
window.addEventListener("resize", () => render.lastData && render(render.lastData));
