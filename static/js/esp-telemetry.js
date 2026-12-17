import {
  bindImageFallback,
  escapeHtml,
  formatDecisionBadge,
  formatEngineShort,
  formatRejectReason,
  formatVerdictSummary,
  hideImageElement,
  renderCapBadge,
  renderSizeBadge,
  showImageElement,
} from "./utils.js?v=20261207d";

export function initEspTelemetryModule({ onOpenSnapshot }) {
  const burstBodyEl = document.getElementById("espBurstBody");
  let lastBurstSig = "";
  let lastEspScanId = null;

  bindImageFallback("liveRawImg", "liveRawPlaceholder", "liveRawViewport");
  bindImageFallback("liveResultImg", "liveResultPlaceholder", "liveResultViewport");

  burstBodyEl.addEventListener("click", (e) => {
    const btn = e.target.closest("button[data-scan-id]");
    if (!btn || btn.disabled) return;
    const scanId = Number(btn.dataset.scanId);
    if (!Number.isNaN(scanId) && onOpenSnapshot) {
      onOpenSnapshot(scanId, btn);
    }
  });

  function updateSlot(imgId, placeholderId, viewportId, endpoint, available, scanId) {
    const img = document.getElementById(imgId);
    const placeholder = document.getElementById(placeholderId);
    const viewport = document.getElementById(viewportId);

    if (!available || !scanId) {
      delete img.dataset.scanId;
      img.removeAttribute("src");
      hideImageElement(img, placeholder, viewport);
      return;
    }

    if (img.dataset.scanId !== String(scanId)) {
      img.dataset.scanId = String(scanId);
      showImageElement(img, placeholder, viewport, `${endpoint}?t=${Date.now()}`);
    }
  }

  function renderConnection(esp = {}) {
    const espCard = document.getElementById("espConnCard");
    const espConnText = document.getElementById("espConnText");
    const espNameVal = document.getElementById("espNameVal");
    const espIpVal = document.getElementById("espIpVal");
    const espLastSeen = document.getElementById("espLastSeen");

    espCard.className = "esp-bar-status";
    if (esp.established) {
      espCard.classList.add("pass");
      espConnText.textContent = "Terhubung";
      espNameVal.textContent = esp.name || "ESP32-CAM";
      espIpVal.textContent = esp.ip || "-";
      espLastSeen.textContent = esp.last_seen_short
        ? `Aktif ${esp.last_seen_short} (${esp.request_count || 1}x)`
        : `Aktif (${esp.request_count || 1}x)`;
    } else {
      espCard.classList.add("wait");
      espConnText.textContent = "Offline";
      espNameVal.textContent = "-";
      espIpVal.textContent = "-";
      espLastSeen.textContent = "Menunggu /upload";
    }

    document.getElementById("espReqCount").textContent = esp.request_count ?? 0;
    document.getElementById("espErrorCount").textContent = esp.error_count ?? 0;

    const frameParts = [];
    if (esp.last_resolution && esp.last_resolution !== "-") {
      frameParts.push(esp.last_resolution);
    }
    if (esp.last_size_kb !== undefined && esp.last_size_kb !== null && esp.last_size_kb > 0) {
      frameParts.push(`${Number(esp.last_size_kb).toFixed(1)} KB`);
    }
    document.getElementById("espLastFrame").textContent = frameParts.length > 0 ? frameParts.join(" · ") : "-";
    document.getElementById("espLastNote").textContent = esp.last_note || "-";
  }

  function renderDetection(data) {
    const espScan = data.esp?.latest_scan || null;
    const modelLabel = data.engine?.model || "best.pt";
    document.getElementById("liveLatencySplit").textContent = `Model: ${modelLabel}`;

    if (!espScan) {
      document.getElementById("liveScanId").textContent = "#0";
      const verdict = document.getElementById("liveVerdict");
      const verdictText = document.getElementById("liveVerdictText");
      verdict.className = "verdict wait";
      verdictText.textContent = "Menunggu Foto";

      document.getElementById("liveConfText").textContent = "0.00%";
      const bar = document.getElementById("liveConfBar");
      bar.style.width = "0%";
      bar.style.backgroundColor = "var(--ink-secondary)";

      document.getElementById("liveLatency").textContent = "-";
      document.getElementById("liveBottleSize").textContent = "-";
      document.getElementById("liveBottleCount").textContent = "0";
      document.getElementById("liveHasCap").textContent = "-";
      document.getElementById("liveDetectionType").textContent = "-";

      if (lastEspScanId !== null) {
        lastEspScanId = null;
      }
      updateSlot("liveRawImg", "liveRawPlaceholder", "liveRawViewport", "", false, null);
      updateSlot("liveResultImg", "liveResultPlaceholder", "liveResultViewport", "", false, null);
      return;
    }

    document.getElementById("liveScanId").textContent = `#${espScan.scan_id}`;

    const verdict = document.getElementById("liveVerdict");
    const verdictText = document.getElementById("liveVerdictText");
    const verdictInfo = formatVerdictSummary(espScan);
    verdict.className = `verdict ${verdictInfo.variant}`;
    verdictText.textContent = verdictInfo.text;

    const confPct = Math.max(0, Math.min(100, (espScan.confidence || 0) * 100));
    document.getElementById("liveConfText").textContent = `${confPct.toFixed(2)}%`;

    const bar = document.getElementById("liveConfBar");
    bar.style.width = `${confPct}%`;
    bar.style.backgroundColor = espScan.decision === "accept"
      ? "var(--pass-ink)"
      : (confPct > 0 ? "var(--wait-ink)" : "var(--ink-secondary)");

    document.getElementById("liveLatency").textContent =
      espScan.inference_ms > 0 ? `${Number(espScan.inference_ms).toFixed(1)} ms` : "-";

    document.getElementById("liveBottleSize").textContent = espScan.bottle_size || "-";
    document.getElementById("liveBottleCount").textContent = espScan.bottle_count ?? 0;
    document.getElementById("liveHasCap").textContent = espScan.bottle_detected
      ? (espScan.has_cap ? "Bertutup" : "Terbuka")
      : "-";
    document.getElementById("liveDetectionType").textContent = formatEngineShort(espScan.detection_type);

    if (espScan.scan_id !== lastEspScanId) {
      lastEspScanId = espScan.scan_id;
      const hasSnap = Boolean(espScan.has_snapshot);
      updateSlot(
        "liveRawImg",
        "liveRawPlaceholder",
        "liveRawViewport",
        `/api/history/${espScan.scan_id}/image/raw`,
        hasSnap,
        espScan.scan_id
      );
      updateSlot(
        "liveResultImg",
        "liveResultPlaceholder",
        "liveResultViewport",
        `/api/history/${espScan.scan_id}/image/result`,
        hasSnap,
        espScan.scan_id
      );
    }
  }

  function renderBurstLog(esp = {}) {
    const recent = Array.isArray(esp.recent_scans) ? esp.recent_scans : [];
    const sig = recent.length > 0
      ? `${recent.length}:${recent[0].scan_id}:${recent[recent.length - 1].scan_id}:${esp.request_count || 0}`
      : `0:${esp.request_count || 0}`;

    if (sig === lastBurstSig) {
      return;
    }
    lastBurstSig = sig;

    if (recent.length === 0) {
      burstBodyEl.innerHTML = `
        <tr>
          <td colspan="7" class="table-state-cell">
            Belum ada kiriman dari ESP32-CAM pada riwayat aktif.
          </td>
        </tr>`;
      return;
    }

    burstBodyEl.innerHTML = recent.map((item) => {
      const decision = item.decision || item.status;
      const isError = decision === "error";
      const { badgeClass, label } = formatDecisionBadge(item);
      const confText = isError ? "-" : `${(Number(item.confidence || 0) * 100).toFixed(2)}%`;
      const msText = isError ? "-" : `${Number(item.inference_ms || 0).toFixed(1)} ms`;
      const reasonText = item.reject_reason ? formatRejectReason(item.reject_reason) : "open_gate";
      const snapBtn = item.has_snapshot
        ? `<button type="button" class="btn-secondary" data-scan-id="${Number(item.scan_id)}">Lihat Foto</button>`
        : '<button type="button" class="btn-secondary" disabled>Tidak Ada</button>';

      return `
        <tr>
          <td class="mono">#${Number(item.scan_id)}</td>
          <td class="mono">${escapeHtml(item.time_short || "-")}</td>
          <td>
            <div class="badge-stack">
              <span class="badge ${badgeClass}">${label}</span>
            </div>
            <span class="cell-sub mono">${escapeHtml(item.action || "-")}</span>
          </td>
          <td>
            <div class="badge-stack">
              ${renderSizeBadge(item.bottle_size)}
              ${renderCapBadge(item)}
            </div>
          </td>
          <td class="mono">${confText}<span class="cell-sub">${msText}</span></td>
          <td class="diag-note"><strong>${escapeHtml(reasonText)}</strong><span class="cell-sub">${escapeHtml(item.note || "-")}</span></td>
          <td>${snapBtn}</td>
        </tr>`;
    }).join("");
  }

  function render(data) {
    renderConnection(data.esp);
    renderDetection(data);
    renderBurstLog(data.esp);
  }

  return { render };
}
