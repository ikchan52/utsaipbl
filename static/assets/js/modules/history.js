import {
  bindImageFallback,
  escapeHtml,
  formatDecisionBadge,
  formatEngineShort,
  formatRejectReason,
  renderCapBadge,
  renderSizeBadge,
  showImageElement,
} from "../core/utils.js?v=20261223b";

export function initHistoryModule({ onRefreshRequested, onAddToQueue, onRemoveFromQueue }) {
  let historyItemsMap = new Map();
  let lastHistoryList = [];
  let lastHistorySignature = "";
  let lastModalTriggerEl = null;
  let activeModalScanId = null;
  const queuedIds = new Set();

  const historyBodyEl = document.getElementById("historyBody");
  const refreshBtn = document.getElementById("historyRefreshBtn");
  const exportBtn = document.getElementById("historyExportBtn");
  const clearBtn = document.getElementById("historyClearBtn");
  const lastSyncEl = document.getElementById("historyLastSync");
  const offlineBannerEl = document.getElementById("offlineBanner");

  const sourceFilterEl = document.getElementById("historySourceFilter");
  const decisionFilterEl = document.getElementById("historyDecisionFilter");
  const reasonFilterEl = document.getElementById("historyReasonFilter");
  const filterCountEl = document.getElementById("historyFilterCount");

  const modalEl = document.getElementById("snapshotModal");
  const modalCloseBtn = document.getElementById("snapshotModalCloseBtn");
  const modalQueueBtn = document.getElementById("snapshotModalQueueBtn");
  const modalTitleEl = document.getElementById("snapshotModalTitle");
  const modalMetaEl = document.getElementById("snapshotModalMeta");

  bindImageFallback("snapshotModalRawImg", "snapshotModalRawEmpty", "snapshotModalRawViewport");
  bindImageFallback("snapshotModalResultImg", "snapshotModalResultEmpty", "snapshotModalResultViewport");

  function getFilteredItems() {
    const sourceFilter = sourceFilterEl ? sourceFilterEl.value : "all";
    const decisionFilter = decisionFilterEl ? decisionFilterEl.value : "all";
    const reasonFilter = reasonFilterEl ? reasonFilterEl.value : "all";

    return lastHistoryList.filter((item) => {
      const decision = item.decision || item.status;
      if (sourceFilter !== "all" && (item.source || "API / Lainnya") !== sourceFilter) {
        return false;
      }
      if (decisionFilter !== "all" && decision !== decisionFilter) {
        return false;
      }
      if (reasonFilter !== "all" && item.reject_reason !== reasonFilter) {
        return false;
      }
      return true;
    });
  }

  function renderTable() {
    const filtered = getFilteredItems();

    if (filterCountEl) {
      filterCountEl.textContent = lastHistoryList.length === 0
        ? "0 scan"
        : `Menampilkan ${filtered.length} dari ${lastHistoryList.length} scan`;
    }

    if (lastHistoryList.length === 0) {
      historyBodyEl.innerHTML = `
        <tr>
          <td colspan="8" class="table-state-cell">
            Belum ada riwayat deteksi. Kirim foto pertama dari ESP32-CAM atau menu Manual Check.
          </td>
        </tr>`;
      return;
    }

    if (filtered.length === 0) {
      historyBodyEl.innerHTML = `
        <tr>
          <td colspan="8" class="table-state-cell">
            Tidak ada data yang cocok dengan filter sumber, decision, atau alasan saat ini.
          </td>
        </tr>`;
      return;
    }

    historyBodyEl.innerHTML = filtered.map((item) => {
      const decision = item.decision || item.status;
      const isError = decision === "error";
      const { badgeClass, label } = formatDecisionBadge(item);
      const timeText = item.time_short || item.timestamp || "-";
      const sourceText = escapeHtml(item.source || "API / Lainnya");
      const ipText = escapeHtml(item.client_ip || "-");
      const confText = isError ? "-" : `${(Number(item.confidence || 0) * 100).toFixed(2)}%`;
      const msText = isError ? "-" : `${Number(item.inference_ms || 0).toFixed(1)} ms`;
      const reasonText = item.reject_reason
        ? formatRejectReason(item.reject_reason)
        : (decision === "accept" ? "open_gate" : "-");
      const engineSub = item.bottle_detected
        ? `${formatEngineShort(item.detection_type)} | ${item.bottle_count ?? 1} botol`
        : formatEngineShort(item.detection_type);
      const isQueued = queuedIds.has(Number(item.scan_id));
      const snapBtn = item.has_snapshot
        ? `<div class="row-actions">
             <button type="button" class="btn btn-outline btn-xs" data-scan-id="${Number(item.scan_id)}">Foto</button>
             <button type="button" class="btn btn-outline btn-xs" data-queue-add="${Number(item.scan_id)}" data-queued="${isQueued ? "true" : "false"}" title="${isQueued ? "Keluarkan dari Antrean Anotasi" : "Masukkan ke Antrean Anotasi"}">${isQueued ? "Batal Antre" : "+ Antrean"}</button>
           </div>`
        : '<button type="button" class="btn btn-ghost btn-xs" disabled>Tidak Ada</button>';

      return `
        <tr>
          <td class="mono">#${Number(item.scan_id)}</td>
          <td class="mono">${escapeHtml(timeText)}<span class="cell-sub">${escapeHtml(item.timestamp || "-")}</span></td>
          <td>${sourceText}<span class="cell-sub mono">${ipText}</span></td>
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
            <span class="cell-sub">${escapeHtml(engineSub)}</span>
          </td>
          <td class="mono">${confText}<span class="cell-sub">${msText}</span></td>
          <td class="diag-note"><strong>${escapeHtml(reasonText)}</strong><span class="cell-sub">${escapeHtml(item.note || "-")}</span></td>
          <td>${snapBtn}</td>
        </tr>`;
    }).join("");
  }

  function updatePanel(data) {
    const totalScans = data.stats?.total_scans ?? 0;
    const acceptCount = data.stats?.accept_count ?? 0;
    const rejectCount = data.stats?.reject_count ?? 0;
    const capRejectCount = data.stats?.cap_reject_count ?? 0;
    const errorCount = data.stats?.error_count ?? 0;

    document.getElementById("historyStatTotal").textContent = totalScans;
    document.getElementById("historyStatAccept").textContent = acceptCount;
    document.getElementById("historyStatReject").textContent = rejectCount;
    document.getElementById("historyStatCap").textContent = capRejectCount;
    document.getElementById("historyStatError").textContent = errorCount;
    lastSyncEl.textContent = data.last_updated
      ? `Update terakhir: ${data.last_updated}`
      : "Terhubung ke server";

    const history = data.history || [];
    lastHistoryList = history;
    historyItemsMap = new Map(history.map((item) => [item.scan_id, item]));
    clearBtn.disabled = history.length === 0 && totalScans === 0;
    exportBtn.disabled = history.length === 0;

    const historySignature = history.length > 0
      ? `${history.length}:${history[0].scan_id}:${history[history.length - 1].scan_id}:${totalScans}`
      : `0:${totalScans}`;

    if (historySignature === lastHistorySignature) {
      return;
    }
    lastHistorySignature = historySignature;
    renderTable();
  }

  function renderError(hasLoadedOnce) {
    lastSyncEl.textContent = "Koneksi ke server terputus";
    if (!hasLoadedOnce) {
      historyBodyEl.innerHTML = `
        <tr>
          <td colspan="8" class="table-state-cell error">
            Gagal memuat riwayat karena server tidak merespons. Jalankan uvicorn lalu klik Muat Ulang Riwayat.
          </td>
        </tr>`;
    }
  }

  function openSnapshotModal(scanId, triggerEl) {
    const item = historyItemsMap.get(scanId);
    if (!item) return;
    activeModalScanId = scanId;
    lastModalTriggerEl = triggerEl || document.activeElement;
    if (modalQueueBtn) {
      const isQueued = queuedIds.has(scanId);
      modalQueueBtn.disabled = !item.has_snapshot;
      modalQueueBtn.textContent = isQueued ? "Batal Antre" : "+ Antrean";
    }

    const decision = item.decision || item.status || "-";
    const capText = item.bottle_detected ? (item.has_cap ? "Bertutup" : "Terbuka") : "-";
    const reasonText = item.reject_reason ? formatRejectReason(item.reject_reason) : "Tidak ada (Accept)";

    modalTitleEl.textContent = `Snapshot Scan #${item.scan_id} (${item.source || "-"})`;
    modalMetaEl.innerHTML = `
      <span>Decision: <strong class="mono">${escapeHtml(decision)} (${escapeHtml(item.action || "-")})</strong></span>
      <span>Ukuran / Tutup: <strong class="mono">${escapeHtml(item.bottle_size || "-")} / ${escapeHtml(capText)}</strong></span>
      <span>Jumlah / Model: <strong class="mono">${Number(item.bottle_count ?? 0)} botol (${escapeHtml(formatEngineShort(item.detection_type))})</strong></span>
      <span>Alasan: <strong>${escapeHtml(reasonText)}</strong></span>
      <span>Waktu: <strong>${escapeHtml(item.timestamp || "-")}</strong></span>
      <span>Frame: <strong class="mono">${escapeHtml(item.resolution || "-")} (${Number(item.size_kb || 0).toFixed(1)} KB)</strong></span>
      <span>Inference Time: <strong class="mono">${Number(item.inference_ms || 0).toFixed(1)} ms</strong></span>
      <span>Diagnostik: <strong>${escapeHtml(item.note || "-")}</strong></span>
    `;

    const cacheBust = Date.now();
    showImageElement(
      document.getElementById("snapshotModalRawImg"),
      document.getElementById("snapshotModalRawEmpty"),
      document.getElementById("snapshotModalRawViewport"),
      `/api/history/${scanId}/image/raw?t=${cacheBust}`
    );
    showImageElement(
      document.getElementById("snapshotModalResultImg"),
      document.getElementById("snapshotModalResultEmpty"),
      document.getElementById("snapshotModalResultViewport"),
      `/api/history/${scanId}/image/result?t=${cacheBust}`
    );

    modalEl.hidden = false;
    modalCloseBtn.focus();
  }

  function closeSnapshotModal() {
    if (modalEl.hidden) return;
    modalEl.hidden = true;
    if (lastModalTriggerEl && document.contains(lastModalTriggerEl)) {
      lastModalTriggerEl.focus();
    }
    lastModalTriggerEl = null;
  }

  async function manualRefresh() {
    refreshBtn.disabled = true;
    refreshBtn.textContent = "Memuat...";
    try {
      if (onRefreshRequested) {
        await onRefreshRequested();
      }
    } finally {
      refreshBtn.disabled = false;
      refreshBtn.textContent = "Muat Ulang Riwayat";
    }
  }

  async function exportCsv() {
    exportBtn.disabled = true;
    exportBtn.textContent = "Mengekspor...";
    try {
      const res = await fetch("/api/history/export", { cache: "no-store" });
      if (!res.ok) {
        offlineBannerEl.classList.add("visible");
        lastSyncEl.textContent = "Gagal mengekspor CSV";
        return;
      }
      const blob = await res.blob();
      const disposition = res.headers.get("Content-Disposition") || "";
      const match = disposition.match(/filename="([^"]+)"/);
      const filename = match ? match[1] : "diagnostic_log.csv";

      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = filename;
      document.body.appendChild(link);
      link.click();
      document.body.removeChild(link);
      URL.revokeObjectURL(url);
    } catch (_err) {
      offlineBannerEl.classList.add("visible");
      lastSyncEl.textContent = "Gagal mengekspor CSV";
    } finally {
      exportBtn.textContent = "Ekspor CSV";
      exportBtn.disabled = historyItemsMap.size === 0;
    }
  }

  async function clearAll() {
    clearBtn.disabled = true;
    clearBtn.textContent = "Menghapus...";
    try {
      const res = await fetch("/api/history", { method: "DELETE" });
      if (!res.ok) {
        offlineBannerEl.classList.add("visible");
        lastSyncEl.textContent = "Gagal menghapus riwayat";
        clearBtn.disabled = false;
        return;
      }
      if (onRefreshRequested) {
        await onRefreshRequested();
      }
    } catch (_err) {
      offlineBannerEl.classList.add("visible");
      lastSyncEl.textContent = "Gagal menghapus riwayat";
      clearBtn.disabled = false;
    } finally {
      clearBtn.textContent = "Hapus Riwayat";
    }
  }

  if (sourceFilterEl) {
    sourceFilterEl.addEventListener("change", renderTable);
  }
  if (decisionFilterEl) {
    decisionFilterEl.addEventListener("change", renderTable);
  }
  if (reasonFilterEl) {
    reasonFilterEl.addEventListener("change", renderTable);
  }

  refreshBtn.addEventListener("click", manualRefresh);
  exportBtn.addEventListener("click", exportCsv);
  clearBtn.addEventListener("click", clearAll);

  historyBodyEl.addEventListener("click", async (e) => {
    const queueBtn = e.target.closest("button[data-queue-add]");
    if (queueBtn && !queueBtn.disabled) {
      const scanId = Number(queueBtn.dataset.queueAdd);
      if (Number.isNaN(scanId)) return;
      const isQueued = queueBtn.dataset.queued === "true";
      queueBtn.disabled = true;
      if (isQueued && onRemoveFromQueue) {
        queueBtn.textContent = "Menghapus...";
        const ok = await onRemoveFromQueue(scanId);
        if (ok) {
          queuedIds.delete(scanId);
          queueBtn.dataset.queued = "false";
          queueBtn.textContent = "+ Antrean";
        } else {
          queueBtn.textContent = "Batal Antre";
        }
      } else if (onAddToQueue) {
        queueBtn.textContent = "Menambah...";
        const ok = await onAddToQueue(scanId);
        if (ok) {
          queuedIds.add(scanId);
          queueBtn.dataset.queued = "true";
          queueBtn.textContent = "Batal Antre";
        } else {
          queueBtn.textContent = "+ Antrean";
        }
      }
      queueBtn.disabled = false;
      return;
    }
    const btn = e.target.closest("button[data-scan-id]");
    if (!btn || btn.disabled) return;
    const scanId = Number(btn.dataset.scanId);
    if (!Number.isNaN(scanId)) {
      openSnapshotModal(scanId, btn);
    }
  });

  if (modalQueueBtn) {
    modalQueueBtn.addEventListener("click", async () => {
      if (activeModalScanId === null) return;
      const isQueued = queuedIds.has(activeModalScanId);
      modalQueueBtn.disabled = true;
      if (isQueued && onRemoveFromQueue) {
        modalQueueBtn.textContent = "Menghapus...";
        const ok = await onRemoveFromQueue(activeModalScanId);
        if (ok) {
          queuedIds.delete(activeModalScanId);
          modalQueueBtn.textContent = "+ Antrean";
        } else {
          modalQueueBtn.textContent = "Batal Antre";
        }
      } else if (onAddToQueue) {
        modalQueueBtn.textContent = "Menambah...";
        const ok = await onAddToQueue(activeModalScanId);
        if (ok) {
          queuedIds.add(activeModalScanId);
          modalQueueBtn.textContent = "Batal Antre";
        } else {
          modalQueueBtn.textContent = "+ Antrean";
        }
      }
      modalQueueBtn.disabled = false;
    });
  }

  modalCloseBtn.addEventListener("click", closeSnapshotModal);
  modalEl.addEventListener("click", (e) => {
    if (e.target.id === "snapshotModal") {
      closeSnapshotModal();
    }
  });

  function syncQueuedIds(scanIds = []) {
    queuedIds.clear();
    scanIds.forEach((id) => queuedIds.add(Number(id)));

    historyBodyEl.querySelectorAll("button[data-queue-add]").forEach((btn) => {
      const sid = Number(btn.dataset.queueAdd);
      const isQueued = queuedIds.has(sid);
      btn.dataset.queued = isQueued ? "true" : "false";
      btn.textContent = isQueued ? "Batal Antre" : "+ Antrean";
      btn.title = isQueued ? "Keluarkan dari Antrean Anotasi" : "Masukkan ke Antrean Anotasi";
      btn.disabled = false;
    });

    if (modalQueueBtn && activeModalScanId !== null) {
      const isQueued = queuedIds.has(activeModalScanId);
      modalQueueBtn.textContent = isQueued ? "Batal Antre" : "+ Antrean";
    }
  }

  return {
    updatePanel,
    renderError,
    openSnapshotModal,
    closeSnapshotModal,
    syncQueuedIds,
  };
}
