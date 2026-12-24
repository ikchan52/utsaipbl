import { escapeHtml } from "../core/utils.js?v=20261223b";

function pct(part, total) {
  if (!total || total <= 0) return 0;
  return Math.round((part / total) * 1000) / 10;
}

function renderBarList(el, rows, emptyText) {
  if (!el) return;
  if (!rows || rows.length === 0) {
    el.innerHTML = `<div class="stat-empty">${escapeHtml(emptyText)}</div>`;
    return;
  }
  const total = rows.reduce((acc, r) => acc + r.count, 0);
  if (total === 0) {
    el.innerHTML = `<div class="stat-empty">${escapeHtml(emptyText)}</div>`;
    return;
  }

  el.innerHTML = rows.map((r) => {
    const percent = pct(r.count, total);
    const widthPct = r.count > 0 ? Math.max(2, Math.min(100, percent)) : 0;
    return `
      <div class="stat-bar-row">
        <div class="stat-bar-head">
          <span class="stat-bar-label">${escapeHtml(r.label)}</span>
          <span class="stat-bar-meta mono">${r.count} (${percent.toFixed(1)}%)</span>
        </div>
        <div class="stat-bar-track" aria-hidden="true">
          <div class="stat-bar-fill ${escapeHtml(r.variant || "info")}" style="width:${widthPct}%"></div>
        </div>
      </div>`;
  }).join("");
}

export function initStatsModule() {
  const acceptRateEl = document.getElementById("statsAcceptRate");
  const acceptSubEl = document.getElementById("statsAcceptSub");
  const totalScanEl = document.getElementById("statsTotalScan");
  const rejectSubEl = document.getElementById("statsRejectSub");
  const avgMsEl = document.getElementById("statsAvgMs");
  const modelSubEl = document.getElementById("statsModelSub");
  const sourceSplitEl = document.getElementById("statsSourceSplit");
  const sourceSubEl = document.getElementById("statsSourceSub");

  const rejectBarsEl = document.getElementById("statsRejectBars");
  const sizeBarsEl = document.getElementById("statsSizeBars");
  const confBarsEl = document.getElementById("statsConfBars");

  function render(data) {
    const stats = data.stats || {};
    const history = Array.isArray(data.history) ? data.history : [];
    const totalScans = Number(stats.total_scans ?? 0);
    const acceptCount = Number(stats.accept_count ?? 0);
    const rejectCount = Number(stats.reject_count ?? 0);
    const errorCount = Number(stats.error_count ?? 0);
    const acceptRate = Number(stats.accept_rate_pct ?? 0);
    const avgMs = Number(stats.avg_inference_ms ?? 0);

    let espCount = 0;
    let manualCount = 0;
    let otherCount = 0;
    let confLow = 0;
    let confMid = 0;
    let confHigh = 0;

    history.forEach((item) => {
      if (item.source === "ESP32-CAM") espCount++;
      else if (item.source === "Manual Check") manualCount++;
      else otherCount++;

      if (item.decision === "accept" || item.decision === "reject") {
        const c = Number(item.confidence || 0);
        if (c >= 0.85) confHigh++;
        else if (c >= 0.50) confMid++;
        else confLow++;
      }
    });

    if (acceptRateEl) acceptRateEl.textContent = `${acceptRate.toFixed(1)}%`;
    if (acceptSubEl) acceptSubEl.textContent = `${acceptCount} accept dari ${acceptCount + rejectCount} valid`;
    if (totalScanEl) totalScanEl.textContent = String(totalScans);
    if (rejectSubEl) rejectSubEl.textContent = `${rejectCount} reject · ${errorCount} error`;
    if (avgMsEl) avgMsEl.textContent = avgMs > 0 ? `${avgMs.toFixed(1)} ms` : "-";
    if (modelSubEl) modelSubEl.textContent = `Model: ${data.engine?.model || "best.pt"}`;
    if (sourceSplitEl) sourceSplitEl.textContent = `${espCount} / ${manualCount}`;
    if (sourceSubEl) {
      sourceSubEl.textContent = otherCount > 0
        ? `ESP32 / Manual (+${otherCount} API)`
        : "ESP32 / Manual";
    }

    const rejectRows = [
      { label: "Tutup terdeteksi (TUTUP)", count: Number(stats.cap_reject_count ?? 0), variant: "fail" },
      { label: "Botol hijau (HIJAU)", count: Number(stats.green_reject_count ?? 0), variant: "green" },
      { label: "Confidence < 85%", count: Number(stats.low_conf_reject_count ?? 0), variant: "wait" },
      { label: "Multi-botol (> 1)", count: Number(stats.multi_reject_count ?? 0), variant: "fail" },
      { label: "Tidak ada botol", count: Number(stats.no_bottle_count ?? 0), variant: "neutral" },
      { label: "Error JPEG", count: errorCount, variant: "wait" },
    ];
    renderBarList(rejectBarsEl, rejectRows, "Belum ada data penolakan pada sesi ini.");

    const sizes = stats.size_counts || {};
    const sizeRows = [
      { label: "S (250-390 ml)", count: Number(sizes.S ?? 0), variant: "info" },
      { label: "M (450-600 ml)", count: Number(sizes.M ?? 0), variant: "info" },
      { label: "L (750-1000 ml)", count: Number(sizes.L ?? 0), variant: "info" },
      { label: "XL (1500 ml)", count: Number(sizes.XL ?? 0), variant: "info" },
    ];
    renderBarList(sizeBarsEl, sizeRows, "Belum ada botol dengan ukuran terdeteksi.");

    const confRows = [
      { label: "Tinggi (>= 85%)", count: confHigh, variant: "pass" },
      { label: "Sedang (50-84%)", count: confMid, variant: "wait" },
      { label: "Rendah (< 50%)", count: confLow, variant: "fail" },
    ];
    renderBarList(confBarsEl, confRows, "Belum ada data confidence untuk ditampilkan.");
  }

  return { render };
}
