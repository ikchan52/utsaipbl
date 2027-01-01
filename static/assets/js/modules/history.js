import {
  bindImageFallback,
  escapeHtml,
  formatDecisionBadge,
  formatEngineShort,
  formatRejectReason,
  showImageElement,
} from "../core/utils.js?v=20261229a";

const MONTH_SHORT_ID = [
  "Jan", "Feb", "Mar", "Apr", "Mei", "Jun",
  "Jul", "Agu", "Sep", "Okt", "Nov", "Des",
];

function formatCompactTimestamp(timestamp, timeShort) {
  const match = String(timestamp || "").match(/^(\d{4})-(\d{2})-(\d{2})\s+(\d{2}:\d{2}:\d{2})/);
  if (match) {
    const yy = match[1].slice(-2);
    return `${match[3]}/${match[2]}/${yy} - ${match[4]}`;
  }
  return timeShort || timestamp || "-";
}

function formatFullTimestamp(timestamp) {
  const match = String(timestamp || "").match(/^(\d{4})-(\d{2})-(\d{2})\s+(\d{2}:\d{2}:\d{2})/);
  if (match) {
    const day = Number(match[3]);
    const month = MONTH_SHORT_ID[Number(match[2]) - 1] || match[2];
    return `${day} ${month} ${match[1]}, ${match[4]}`;
  }
  return timestamp || "-";
}

function renderIconLabel(iconName, text) {
  return `<span class="ms-icon ms-icon-sm" aria-hidden="true">${iconName}</span><span>${escapeHtml(text)}</span>`;
}

function queueBtnMarkup(status) {
  if (status === "exported") {
    return renderIconLabel("check_circle", "Sudah Diekspor");
  }
  if (status === "pending" || status === "skipped") {
    return renderIconLabel("remove_circle", "Batal Antre");
  }
  return renderIconLabel("add_circle", "Antrean");
}

function formatRowSummary(item) {
  const decision = item.decision || item.status;
  const confVal = Number(item.confidence || 0);
  const confPct = `${Math.round(confVal * 100)}%`;

  if (decision === "error") {
    return item.note || "Gagal diproses";
  }
  if (decision === "accept") {
    const sizeText = item.bottle_size ? `Botol ${item.bottle_size}` : "Diterima";
    return `${sizeText} · ${confPct}`;
  }

  switch (item.reject_reason) {
    case "no_bottle_detected":
      return "Tidak ada botol";
    case "multiple_bottles_detected":
      return `${Number(item.bottle_count ?? 2)} botol · ${confPct}`;
    case "cap_detected":
      return `Tutup terdeteksi · ${confPct}`;
    case "green_bottle_detected":
      return `Botol hijau · ${confPct}`;
    case "low_confidence_uncertain":
      return `${item.bottle_size ? `Botol ${item.bottle_size} (ragu)` : "Conf rendah"} · ${confPct}`;
    default: {
      const base = formatRejectReason(item.reject_reason);
      return confVal > 0 ? `${base} · ${confPct}` : base;
    }
  }
}

function formatCapLabel(entry) {
  if (!entry || !entry.bottle_detected) return "-";
  return entry.has_cap ? "Bertutup" : "Terbuka";
}

function formatReasonLabel(entry) {
  if (!entry) return "-";
  if ((entry.decision || entry.status) === "error") return "Error JPEG";
  return entry.reject_reason ? formatRejectReason(entry.reject_reason) : "Tidak ada (Accept)";
}

function formatDimPair(entry) {
  if (!entry) return "-";
  if (entry.est_length_cm != null && entry.est_width_cm != null) {
    return `~${Number(entry.est_length_cm).toFixed(1)} × ${Number(entry.est_width_cm).toFixed(1)} cm`;
  }
  const dimParts = entry.est_dim_cm ? String(entry.est_dim_cm).split("x") : [];
  if (dimParts.length === 2) {
    return `~${dimParts[0].trim()} × ${dimParts[1].trim()} cm`;
  }
  return entry.est_dim_cm ? `~${entry.est_dim_cm} cm` : "-";
}

function formatConfidenceText(entry) {
  if (!entry) return "-";
  if ((entry.decision || entry.status) === "error") return "-";
  return `${(Number(entry.confidence || 0) * 100).toFixed(1)}%`;
}

function formatConfidenceDelta(delta) {
  const pct = Number(delta || 0) * 100;
  const sign = pct > 0 ? "+" : "";
  return `${sign}${pct.toFixed(1)}%`;
}

function formatInferenceText(entry) {
  if (!entry) return "-";
  if ((entry.decision || entry.status) === "error") return "-";
  return `${Number(entry.inference_ms || 0).toFixed(1)} ms`;
}

export function initHistoryModule({ onRefreshRequested, onAddToQueue, onRemoveFromQueue }) {
  let historyItemsMap = new Map();
  let lastHistoryList = [];
  let lastHistorySignature = "";
  let lastModalTriggerEl = null;
  let activeModalScanId = null;
  let lastRescanTriggerEl = null;
  let activeRescanScanId = null;
  let rescanRequestToken = 0;
  let rescanAbortController = null;
  let currentPage = 1;
  let pageSize = 10;
  const queueStatusMap = new Map();

  function applyQueueBtnState(btn, status, hasSnapshot = true) {
    if (!btn) return;
    if (status === "exported") {
      btn.classList.remove("btn-outline");
      btn.classList.add("btn-exported");
      btn.dataset.queued = "exported";
      btn.innerHTML = queueBtnMarkup("exported");
      btn.title = "Foto sudah diekspor ke ZIP";
      btn.disabled = true;
      return;
    }
    const isQueued = status === "pending" || status === "skipped";
    btn.classList.remove("btn-exported");
    btn.classList.add("btn-outline");
    btn.dataset.queued = isQueued ? "true" : "false";
    btn.innerHTML = queueBtnMarkup(isQueued ? status : null);
    btn.title = isQueued ? "Keluarkan dari Antrean Anotasi" : "Masukkan ke Antrean Anotasi";
    btn.disabled = !hasSnapshot;
  }

  const historyBodyEl = document.getElementById("historyBody");
  const refreshBtn = document.getElementById("historyRefreshBtn");
  const exportBtn = document.getElementById("historyExportBtn");
  const clearBtn = document.getElementById("historyClearBtn");
  const lastSyncEl = document.getElementById("historyLastSync");
  const offlineBannerEl = document.getElementById("offlineBanner");

  const searchInputEl = document.getElementById("historySearchInput");
  const sourceFilterEl = document.getElementById("historySourceFilter");
  const decisionFilterEl = document.getElementById("historyDecisionFilter");
  const reasonFilterEl = document.getElementById("historyReasonFilter");
  const filterCountEl = document.getElementById("historyFilterCount");
  const paginationBarEl = document.getElementById("historyPaginationBar");
  const pageSizeEl = document.getElementById("historyPageSize");
  const pageInfoEl = document.getElementById("historyPageInfo");
  const prevPageBtn = document.getElementById("historyPrevBtn");
  const nextPageBtn = document.getElementById("historyNextBtn");

  const modalEl = document.getElementById("snapshotModal");
  const modalCloseBtn = document.getElementById("snapshotModalCloseBtn");
  const modalRescanBtn = document.getElementById("snapshotModalRescanBtn");
  const modalQueueBtn = document.getElementById("snapshotModalQueueBtn");
  const modalTitleEl = document.getElementById("snapshotModalTitle");
  const modalSourceBadgeEl = document.getElementById("snapshotModalSourceBadge");
  const modalMetaEl = document.getElementById("snapshotModalMeta");

  const rescanModalEl = document.getElementById("rescanModal");
  const rescanCloseBtn = document.getElementById("rescanModalCloseBtn");
  const rescanRerunBtn = document.getElementById("rescanModalRerunBtn");
  const rescanTitleEl = document.getElementById("rescanModalTitle");
  const rescanSourceBadgeEl = document.getElementById("rescanModalSourceBadge");
  const rescanStatusEl = document.getElementById("rescanModalStatus");
  const rescanDiffBannerEl = document.getElementById("rescanModalDiffBanner");
  const rescanRawDetailsEl = document.getElementById("rescanModalRawDetails");
  const rescanOldImgEl = document.getElementById("rescanModalOldImg");
  const rescanOldEmptyEl = document.getElementById("rescanModalOldEmpty");
  const rescanOldViewportEl = document.getElementById("rescanModalOldViewport");
  const rescanNewImgEl = document.getElementById("rescanModalNewImg");
  const rescanNewEmptyEl = document.getElementById("rescanModalNewEmpty");
  const rescanNewViewportEl = document.getElementById("rescanModalNewViewport");
  const rescanRawImgEl = document.getElementById("rescanModalRawImg");
  const rescanRawEmptyEl = document.getElementById("rescanModalRawEmpty");
  const rescanRawViewportEl = document.getElementById("rescanModalRawViewport");
  const rescanMetaEl = document.getElementById("rescanModalMeta");

  bindImageFallback("snapshotModalRawImg", "snapshotModalRawEmpty", "snapshotModalRawViewport");
  bindImageFallback("snapshotModalResultImg", "snapshotModalResultEmpty", "snapshotModalResultViewport");
  bindImageFallback("rescanModalOldImg", "rescanModalOldEmpty", "rescanModalOldViewport");
  bindImageFallback("rescanModalNewImg", "rescanModalNewEmpty", "rescanModalNewViewport");
  bindImageFallback("rescanModalRawImg", "rescanModalRawEmpty", "rescanModalRawViewport");

  function getFilteredItems() {
    const query = (searchInputEl ? searchInputEl.value : "").trim().toLowerCase();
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
      if (query) {
        const cleanQuery = query.replace(/^#/, "");
        const haystack = [
          String(item.scan_id ?? ""),
          `#${item.scan_id ?? ""}`,
          item.source || "",
          item.bottle_size || "",
          item.reject_reason || "",
          formatRejectReason(item.reject_reason),
          item.note || "",
          item.timestamp || "",
        ].join(" ").toLowerCase();
        if (!haystack.includes(query) && !String(item.scan_id ?? "").includes(cleanQuery)) {
          return false;
        }
      }
      return true;
    });
  }

  function updatePaginationUi(totalFiltered, totalPages) {
    if (paginationBarEl) {
      paginationBarEl.hidden = totalFiltered === 0;
    }
    if (pageInfoEl) {
      pageInfoEl.textContent = `Halaman ${currentPage} dari ${totalPages}`;
    }
    if (prevPageBtn) {
      prevPageBtn.disabled = currentPage <= 1;
    }
    if (nextPageBtn) {
      nextPageBtn.disabled = currentPage >= totalPages;
    }
  }

  function formatDimensionCell(estDimCm) {
    if (!estDimCm) return "-";
    const parts = String(estDimCm).split("x");
    if (parts.length !== 2) return escapeHtml(`~${estDimCm} cm`);
    return `<div>Panjang : ~${escapeHtml(parts[0].trim())} cm</div><div>Lebar : ~${escapeHtml(parts[1].trim())} cm</div>`;
  }

  function renderTable() {
    const filtered = getFilteredItems();
    const totalPages = Math.max(1, Math.ceil(filtered.length / pageSize));
    if (currentPage > totalPages) currentPage = totalPages;
    if (currentPage < 1) currentPage = 1;

    const startIdx = (currentPage - 1) * pageSize;
    const pageItems = filtered.slice(startIdx, startIdx + pageSize);

    if (filterCountEl) {
      if (lastHistoryList.length === 0) {
        filterCountEl.textContent = "0 scan";
      } else if (filtered.length === 0) {
        filterCountEl.textContent = `0 dari ${lastHistoryList.length} scan`;
      } else {
        filterCountEl.textContent = `Menampilkan ${startIdx + 1}-${startIdx + pageItems.length} dari ${filtered.length} scan`;
      }
    }

    updatePaginationUi(filtered.length, totalPages);

    if (lastHistoryList.length === 0) {
      historyBodyEl.innerHTML = `
        <tr>
          <td colspan="7" class="table-state-cell">
            Belum ada riwayat deteksi. Kirim foto pertama dari ESP32-CAM atau menu Manual Check.
          </td>
        </tr>`;
      return;
    }

    if (filtered.length === 0) {
      historyBodyEl.innerHTML = `
        <tr>
          <td colspan="7" class="table-state-cell">
            Tidak ada data yang cocok dengan filter atau pencarian saat ini.
          </td>
        </tr>`;
      return;
    }

    historyBodyEl.innerHTML = pageItems.map((item) => {
      const { badgeClass, label } = formatDecisionBadge(item);
      const timeText = formatCompactTimestamp(item.timestamp, item.time_short);
      const sourceText = escapeHtml(item.source || "API / Lainnya");
      const summaryText = escapeHtml(formatRowSummary(item));
      const sid = Number(item.scan_id);
      const qStatus = queueStatusMap.get(sid) || null;
      const isExported = qStatus === "exported";
      const isQueued = qStatus === "pending" || qStatus === "skipped";
      const queueBtnHtml = isExported
        ? `<button type="button" class="btn btn-exported btn-sm btn-action" data-queue-add="${sid}" data-queued="exported" disabled title="Foto sudah diekspor ke ZIP">${queueBtnMarkup("exported")}</button>`
        : `<button type="button" class="btn btn-outline btn-sm btn-action" data-queue-add="${sid}" data-queued="${isQueued ? "true" : "false"}" title="${isQueued ? "Keluarkan dari Antrean Anotasi" : "Masukkan ke Antrean Anotasi"}">${queueBtnMarkup(isQueued ? qStatus : null)}</button>`;
      const deleteBtnHtml = `<button type="button" class="btn btn-error btn-outline btn-sm btn-square" data-delete-scan="${sid}" title="Hapus scan #${sid}" aria-label="Hapus scan #${sid}"><span class="ms-icon ms-icon-sm" aria-hidden="true">delete</span></button>`;
      const actionHtml = item.has_snapshot
        ? `<div class="row-actions">
             <button type="button" class="btn btn-outline btn-sm btn-action" data-scan-id="${sid}">${renderIconLabel("visibility", "Detail")}</button>
             <button type="button" class="btn btn-outline btn-sm btn-action" data-rescan-id="${sid}" title="Bandingkan scan ulang (read-only)">${renderIconLabel("replay", "Banding")}</button>
             ${queueBtnHtml}
             ${deleteBtnHtml}
           </div>`
        : `<div class="row-actions">
             <button type="button" class="btn btn-ghost btn-sm btn-action" disabled>${renderIconLabel("hide_image", "Tidak Ada")}</button>
             ${deleteBtnHtml}
           </div>`;

      return `
        <tr>
          <td class="cell-num cell-center">#${sid}</td>
          <td class="cell-num cell-center">${escapeHtml(timeText)}</td>
          <td class="cell-nowrap cell-center">${sourceText}</td>
          <td class="cell-nowrap cell-center"><span class="badge ${badgeClass}">${label}</span></td>
          <td class="diag-note">${summaryText}</td>
          <td class="cell-num cell-nowrap">${formatDimensionCell(item.est_dim_cm)}</td>
          <td class="cell-nowrap cell-center">${actionHtml}</td>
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
    if (!hasLoadedOnce) {
      historyBodyEl.innerHTML = `
        <tr>
          <td colspan="7" class="table-state-cell error">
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
    if (modalRescanBtn) {
      const hasSnap = Boolean(item.has_snapshot);
      modalRescanBtn.hidden = !hasSnap;
      modalRescanBtn.disabled = !hasSnap;
    }
    if (modalQueueBtn) {
      applyQueueBtnState(modalQueueBtn, queueStatusMap.get(scanId) || null, Boolean(item.has_snapshot));
    }

    const decision = item.decision || item.status || "-";
    const isError = decision === "error";
    const { badgeClass, label } = formatDecisionBadge(item);
    const capText = item.bottle_detected ? (item.has_cap ? "Bertutup" : "Terbuka") : "-";
    const dimParts = item.est_dim_cm ? String(item.est_dim_cm).split("x") : [];
    const estLengthText = item.est_length_cm != null
      ? `~${Number(item.est_length_cm).toFixed(1)} cm`
      : (dimParts.length === 2 ? `~${dimParts[0].trim()} cm` : "-");
    const estWidthText = item.est_width_cm != null
      ? `~${Number(item.est_width_cm).toFixed(1)} cm`
      : (dimParts.length === 2 ? `~${dimParts[1].trim()} cm` : "-");
    const reasonText = item.reject_reason ? formatRejectReason(item.reject_reason) : "Tidak ada (Accept)";
    const confText = isError ? "-" : `${(Number(item.confidence || 0) * 100).toFixed(1)}%`;
    const msText = isError ? "-" : `${Number(item.inference_ms || 0).toFixed(1)} ms`;
    const frameText = `${item.resolution || "-"} · ${Number(item.size_kb || 0).toFixed(1)} KB`;
    const engineText = `${Number(item.bottle_count ?? 0)} botol · ${formatEngineShort(item.detection_type)}`;

    modalTitleEl.textContent = `Snapshot Scan #${item.scan_id}`;
    if (modalSourceBadgeEl) {
      modalSourceBadgeEl.textContent = item.source || "API / Lainnya";
      modalSourceBadgeEl.hidden = false;
    }
    modalMetaEl.innerHTML = `
      <div class="modal-meta-item">
        <span class="modal-meta-label">Keputusan</span>
        <span class="modal-meta-value">
          <span class="badge ${badgeClass}">${escapeHtml(label)}</span>
          <span class="modal-meta-sub mono">${escapeHtml(item.action || "-")}</span>
        </span>
      </div>
      <div class="modal-meta-item">
        <span class="modal-meta-label">Alasan</span>
        <span class="modal-meta-value">${escapeHtml(reasonText)}</span>
      </div>
      <div class="modal-meta-item">
        <span class="modal-meta-label">Ukuran Botol</span>
        <span class="modal-meta-value">${escapeHtml(item.bottle_size || "-")} · ${escapeHtml(capText)}</span>
      </div>
      <div class="modal-meta-item">
        <span class="modal-meta-label">Dimensi Panjang</span>
        <span class="modal-meta-value mono">${escapeHtml(estLengthText)}</span>
      </div>
      <div class="modal-meta-item">
        <span class="modal-meta-label">Dimensi Lebar</span>
        <span class="modal-meta-value mono">${escapeHtml(estWidthText)}</span>
      </div>
      <div class="modal-meta-item">
        <span class="modal-meta-label">Confidence</span>
        <span class="modal-meta-value mono">${escapeHtml(confText)}</span>
      </div>
      <div class="modal-meta-item">
        <span class="modal-meta-label">Jumlah / Model</span>
        <span class="modal-meta-value">${escapeHtml(engineText)}</span>
      </div>
      <div class="modal-meta-item">
        <span class="modal-meta-label">Inference</span>
        <span class="modal-meta-value mono">${escapeHtml(msText)}</span>
      </div>
      <div class="modal-meta-item">
        <span class="modal-meta-label">Frame</span>
        <span class="modal-meta-value mono">${escapeHtml(frameText)}</span>
      </div>
      <div class="modal-meta-item">
        <span class="modal-meta-label">Waktu</span>
        <span class="modal-meta-value mono">${escapeHtml(formatFullTimestamp(item.timestamp))}</span>
      </div>
      <div class="modal-meta-note">
        <span class="modal-meta-label">Catatan</span>
        <span class="modal-meta-value">${escapeHtml(item.note || "-")}</span>
      </div>
      <div class="modal-meta-note">
        <details>
          <summary class="modal-meta-label" style="cursor:pointer;">Log JSON</summary>
          <pre class="mono" style="margin-top:6px;padding:10px;border-radius:8px;background:var(--surface-soft);color:var(--ink);border:1px solid var(--line);font-size:12px;line-height:1.45;overflow-x:auto;white-space:pre-wrap;max-height:220px;">${escapeHtml(JSON.stringify(item.response_json || {}, null, 2))}</pre>
        </details>
      </div>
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
    activeModalScanId = null;
    if (lastModalTriggerEl && document.contains(lastModalTriggerEl)) {
      lastModalTriggerEl.focus();
    }
    lastModalTriggerEl = null;
  }

  function setRescanStatus(message, variant = "info") {
    if (!rescanStatusEl) return;
    if (!message) {
      rescanStatusEl.hidden = true;
      rescanStatusEl.textContent = "";
      return;
    }
    rescanStatusEl.hidden = false;
    rescanStatusEl.textContent = message;
    if (variant === "error") {
      rescanStatusEl.style.borderColor = "#dc2626";
      rescanStatusEl.style.color = "#dc2626";
    } else if (variant === "ok") {
      rescanStatusEl.style.borderColor = "#16a34a";
      rescanStatusEl.style.color = "var(--ink)";
    } else {
      rescanStatusEl.style.borderColor = "var(--line)";
      rescanStatusEl.style.color = "var(--ink)";
    }
  }

  function setRescanNewPlaceholder(message) {
    if (rescanNewImgEl) {
      rescanNewImgEl.classList.add("is-hidden");
      rescanNewImgEl.removeAttribute("src");
    }
    if (rescanNewViewportEl) {
      rescanNewViewportEl.classList.remove("has-media");
    }
    if (rescanNewEmptyEl) {
      rescanNewEmptyEl.textContent = message;
      rescanNewEmptyEl.classList.remove("is-hidden");
    }
  }

  function renderRescanDiffBanner(scanId, oldEntry, newEntry, diff) {
    if (!rescanDiffBannerEl) return;
    if (!diff) {
      rescanDiffBannerEl.style.borderColor = "var(--line)";
      rescanDiffBannerEl.innerHTML = `Riwayat lama untuk scan <strong>#${Number(scanId)}</strong> tidak ditemukan di log; menampilkan hasil scan ulang read-only.`;
      rescanDiffBannerEl.hidden = false;
      return;
    }

    const deltaText = formatConfidenceDelta(diff.confidence_delta);
    if (!diff.any_changed) {
      rescanDiffBannerEl.style.borderColor = "#16a34a";
      rescanDiffBannerEl.innerHTML = `
        <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
          <span class="badge badge-ghost">Tidak Berubah</span>
          <span>Keputusan, ukuran, status tutup, dan alasan tetap sama.</span>
          <span class="mono" style="margin-left:auto;">Δ Confidence: ${escapeHtml(deltaText)}</span>
        </div>`;
      rescanDiffBannerEl.hidden = false;
      return;
    }

    const changes = [];
    if (diff.decision_changed) {
      const oldDec = String(oldEntry?.decision || oldEntry?.status || "-").toUpperCase();
      const newDec = String(newEntry?.decision || "-").toUpperCase();
      changes.push(`Keputusan: ${oldDec} → ${newDec}`);
    }
    if (diff.size_changed) {
      changes.push(`Ukuran: ${oldEntry?.bottle_size || "-"} → ${newEntry?.bottle_size || "-"}`);
    }
    if (diff.cap_changed) {
      changes.push(`Tutup: ${formatCapLabel(oldEntry)} → ${formatCapLabel(newEntry)}`);
    }
    if (diff.reason_changed) {
      changes.push(`Alasan: ${formatReasonLabel(oldEntry)} → ${formatReasonLabel(newEntry)}`);
    }

    rescanDiffBannerEl.style.borderColor = "#d97706";
    rescanDiffBannerEl.innerHTML = `
      <div style="display:flex;flex-direction:column;gap:4px;">
        <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
          <span class="badge badge-ghost">Hasil Berubah</span>
          <span class="mono" style="margin-left:auto;">Δ Confidence: ${escapeHtml(deltaText)}</span>
        </div>
        <div>${changes.map((c) => escapeHtml(c)).join(" · ")}</div>
      </div>`;
    rescanDiffBannerEl.hidden = false;
  }

  function renderRescanMeta(oldEntry, newEntry, diff) {
    if (!rescanMetaEl) return;

    const oldBadge = oldEntry ? formatDecisionBadge(oldEntry) : { badgeClass: "badge-ghost", label: "-" };
    const newBadge = formatDecisionBadge(newEntry);

    const oldEngine = oldEntry
      ? `${Number(oldEntry.bottle_count ?? 0)} botol · ${formatEngineShort(oldEntry.detection_type)}`
      : "-";
    const newEngine = `${Number(newEntry?.bottle_count ?? 0)} botol · ${formatEngineShort(newEntry?.detection_type)}`;

    const oldFrame = oldEntry
      ? `${oldEntry.resolution || "-"} · ${Number(oldEntry.size_kb || 0).toFixed(1)} KB`
      : "-";
    const newFrame = `${newEntry?.resolution || "-"} · ${Number(newEntry?.size_kb || 0).toFixed(1)} KB`;

    const oldSizeCap = oldEntry ? `${oldEntry.bottle_size || "-"} · ${formatCapLabel(oldEntry)}` : "-";
    const newSizeCap = `${newEntry?.bottle_size || "-"} · ${formatCapLabel(newEntry)}`;

    const confDeltaSuffix = diff ? ` <span class="mono">(${escapeHtml(formatConfidenceDelta(diff.confidence_delta))})</span>` : "";

    function metaRow(label, oldHtml, newHtml, changed = false) {
      const rowStyle = changed ? ` style="background:var(--surface-soft);font-weight:600;"` : "";
      const marker = changed ? ` <span class="badge badge-ghost badge-sm">Berubah</span>` : "";
      return `<tr${rowStyle}><td>${escapeHtml(label)}${marker}</td><td>${oldHtml}</td><td>${newHtml}</td></tr>`;
    }

    const oldDecisionHtml = oldEntry
      ? `<span class="badge ${oldBadge.badgeClass}">${escapeHtml(oldBadge.label)}</span> <span class="mono">${escapeHtml(oldEntry.action || "-")}</span>`
      : "-";
    const newDecisionHtml = `<span class="badge ${newBadge.badgeClass}">${escapeHtml(newBadge.label)}</span> <span class="mono">${escapeHtml(newEntry?.action || "-")}</span>`;

    const rowsHtml = [
      metaRow("Keputusan", oldDecisionHtml, newDecisionHtml, Boolean(diff?.decision_changed)),
      metaRow("Alasan", escapeHtml(formatReasonLabel(oldEntry)), escapeHtml(formatReasonLabel(newEntry)), Boolean(diff?.reason_changed)),
      metaRow("Ukuran & Tutup", escapeHtml(oldSizeCap), escapeHtml(newSizeCap), Boolean(diff?.size_changed || diff?.cap_changed)),
      metaRow("Confidence", `<span class="mono">${escapeHtml(formatConfidenceText(oldEntry))}</span>`, `<span class="mono">${escapeHtml(formatConfidenceText(newEntry))}</span>${confDeltaSuffix}`, false),
      metaRow("Jumlah / Model", escapeHtml(oldEngine), escapeHtml(newEngine), false),
      metaRow("Estimasi Dimensi", `<span class="mono">${escapeHtml(formatDimPair(oldEntry))}</span>`, `<span class="mono">${escapeHtml(formatDimPair(newEntry))}</span>`, false),
      metaRow("Inference", `<span class="mono">${escapeHtml(formatInferenceText(oldEntry))}</span>`, `<span class="mono">${escapeHtml(formatInferenceText(newEntry))}</span>`, false),
      metaRow("Frame", `<span class="mono">${escapeHtml(oldFrame)}</span>`, `<span class="mono">${escapeHtml(newFrame)}</span>`, false),
      metaRow("Waktu", `<span class="mono">${escapeHtml(oldEntry ? formatFullTimestamp(oldEntry.timestamp) : "-")}</span>`, `<span class="mono">${escapeHtml(formatFullTimestamp(newEntry?.timestamp))}</span>`, false),
    ].join("");

    rescanMetaEl.innerHTML = `
      <div class="table-scroll" style="border:1px solid var(--line);border-radius:8px;overflow:hidden;">
        <table class="table table-xs">
          <thead>
            <tr>
              <th>Parameter</th>
              <th>Hasil Lama</th>
              <th>Hasil Baru (Read-Only)</th>
            </tr>
          </thead>
          <tbody>${rowsHtml}</tbody>
        </table>
      </div>
      <div class="compare-grid">
        <div class="modal-meta-note">
          <span class="modal-meta-label">Catatan Lama</span>
          <span class="modal-meta-value">${escapeHtml(oldEntry?.note || "-")}</span>
        </div>
        <div class="modal-meta-note">
          <span class="modal-meta-label">Catatan Baru</span>
          <span class="modal-meta-value">${escapeHtml(newEntry?.note || "-")}</span>
        </div>
      </div>
      <details>
        <summary class="modal-meta-label" style="cursor:pointer;">Lihat JSON Lama vs Baru</summary>
        <div class="compare-grid" style="margin-top:8px;">
          <div>
            <div class="viewport-label">JSON Lama</div>
            <pre class="mono" style="margin:0;padding:10px;border-radius:8px;background:var(--surface-soft);color:var(--ink);border:1px solid var(--line);font-size:12px;line-height:1.45;overflow-x:auto;white-space:pre-wrap;max-height:220px;">${escapeHtml(JSON.stringify(oldEntry?.response_json || {}, null, 2))}</pre>
          </div>
          <div>
            <div class="viewport-label">JSON Baru</div>
            <pre class="mono" style="margin:0;padding:10px;border-radius:8px;background:var(--surface-soft);color:var(--ink);border:1px solid var(--line);font-size:12px;line-height:1.45;overflow-x:auto;white-space:pre-wrap;max-height:220px;">${escapeHtml(JSON.stringify(newEntry?.response_json || {}, null, 2))}</pre>
          </div>
        </div>
      </details>
    `;
  }

  async function executeRescan(scanId) {
    if (rescanAbortController) {
      rescanAbortController.abort();
    }
    const token = ++rescanRequestToken;
    const controller = new AbortController();
    rescanAbortController = controller;

    if (rescanRerunBtn) {
      rescanRerunBtn.disabled = true;
    }
    if (rescanDiffBannerEl) {
      rescanDiffBannerEl.hidden = true;
      rescanDiffBannerEl.innerHTML = "";
    }
    if (rescanMetaEl) {
      rescanMetaEl.innerHTML = "";
    }
    setRescanNewPlaceholder("Memproses ulang foto asli...");
    setRescanStatus("Menjalankan ulang pipeline 4-lapis secara read-only (log, snapshot, dan antrean tidak berubah)...", "info");

    try {
      const res = await fetch(`/api/history/${Number(scanId)}/rescan`, {
        method: "POST",
        cache: "no-store",
        signal: controller.signal,
      });
      if (!res.ok) {
        const errPayload = await res.json().catch(() => ({}));
        throw new Error(errPayload.detail || `HTTP ${res.status}`);
      }
      const payload = await res.json();
      if (token !== rescanRequestToken || activeRescanScanId !== scanId) return;

      const oldEntry = payload.old || historyItemsMap.get(scanId) || null;
      const newEntry = payload.new || null;
      const diff = payload.diff || null;
      const dataUrl = String(payload.result_image_data_url || "");

      if (dataUrl.startsWith("data:image/jpeg;base64,")) {
        if (rescanNewEmptyEl) {
          rescanNewEmptyEl.textContent = "Snapshot hasil baru gagal dimuat.";
        }
        showImageElement(rescanNewImgEl, rescanNewEmptyEl, rescanNewViewportEl, dataUrl);
      } else {
        setRescanNewPlaceholder("Gambar hasil baru tidak tersedia.");
      }

      renderRescanDiffBanner(scanId, oldEntry, newEntry, diff);
      renderRescanMeta(oldEntry, newEntry, diff);
      setRescanStatus(
        `Selesai dalam ${formatInferenceText(newEntry)} (read-only — riwayat, snapshot, dan antrean tidak diubah).`,
        "ok"
      );
    } catch (err) {
      if (err && err.name === "AbortError") return;
      if (token !== rescanRequestToken || activeRescanScanId !== scanId) return;
      setRescanNewPlaceholder("Scan ulang gagal. Klik Jalankan Ulang untuk mencoba lagi.");
      setRescanStatus(`Gagal scan ulang #${scanId}: ${err?.message || err}`, "error");
    } finally {
      if (token === rescanRequestToken) {
        rescanAbortController = null;
        if (rescanRerunBtn) {
          rescanRerunBtn.disabled = false;
        }
      }
    }
  }

  function openRescanModal(scanId, triggerEl) {
    if (!rescanModalEl) return;
    const item = historyItemsMap.get(scanId) || null;
    activeRescanScanId = scanId;
    lastRescanTriggerEl = triggerEl || document.activeElement;

    if (rescanTitleEl) {
      rescanTitleEl.textContent = `Bandingkan Scan #${scanId}`;
    }
    if (rescanSourceBadgeEl) {
      if (item?.source) {
        rescanSourceBadgeEl.textContent = item.source;
        rescanSourceBadgeEl.hidden = false;
      } else {
        rescanSourceBadgeEl.hidden = true;
      }
    }
    if (rescanRawDetailsEl) {
      rescanRawDetailsEl.open = false;
    }

    const cacheBust = Date.now();
    if (rescanOldEmptyEl) {
      rescanOldEmptyEl.textContent = "Snapshot hasil lama tidak ditemukan.";
    }
    if (rescanRawEmptyEl) {
      rescanRawEmptyEl.textContent = "Snapshot foto asli tidak ditemukan.";
    }
    showImageElement(
      rescanOldImgEl,
      rescanOldEmptyEl,
      rescanOldViewportEl,
      `/api/history/${Number(scanId)}/image/result?t=${cacheBust}`
    );
    showImageElement(
      rescanRawImgEl,
      rescanRawEmptyEl,
      rescanRawViewportEl,
      `/api/history/${Number(scanId)}/image/raw?t=${cacheBust}`
    );

    rescanModalEl.hidden = false;
    if (rescanCloseBtn) {
      rescanCloseBtn.focus();
    }
    executeRescan(scanId);
  }

  function closeRescanModal() {
    if (!rescanModalEl || rescanModalEl.hidden) return false;
    rescanRequestToken += 1;
    if (rescanAbortController) {
      rescanAbortController.abort();
      rescanAbortController = null;
    }
    rescanModalEl.hidden = true;
    activeRescanScanId = null;
    if (rescanRerunBtn) {
      rescanRerunBtn.disabled = false;
    }
    if (lastRescanTriggerEl && document.contains(lastRescanTriggerEl)) {
      lastRescanTriggerEl.focus();
    }
    lastRescanTriggerEl = null;
    return true;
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
    if (lastSyncEl) lastSyncEl.textContent = "";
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
    if (lastSyncEl) lastSyncEl.textContent = "";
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
      clearBtn.textContent = "Hapus Semua";
    }
  }

  function resetAndRender() {
    currentPage = 1;
    renderTable();
  }

  if (searchInputEl) {
    searchInputEl.addEventListener("input", resetAndRender);
  }
  if (sourceFilterEl) {
    sourceFilterEl.addEventListener("change", resetAndRender);
  }
  if (decisionFilterEl) {
    decisionFilterEl.addEventListener("change", resetAndRender);
  }
  if (reasonFilterEl) {
    reasonFilterEl.addEventListener("change", resetAndRender);
  }
  if (pageSizeEl) {
    pageSizeEl.addEventListener("change", () => {
      pageSize = Number(pageSizeEl.value) || 10;
      resetAndRender();
    });
  }
  if (prevPageBtn) {
    prevPageBtn.addEventListener("click", () => {
      if (currentPage > 1) {
        currentPage -= 1;
        renderTable();
      }
    });
  }
  if (nextPageBtn) {
    nextPageBtn.addEventListener("click", () => {
      const totalPages = Math.max(1, Math.ceil(getFilteredItems().length / pageSize));
      if (currentPage < totalPages) {
        currentPage += 1;
        renderTable();
      }
    });
  }

  refreshBtn.addEventListener("click", manualRefresh);
  exportBtn.addEventListener("click", exportCsv);
  clearBtn.addEventListener("click", clearAll);

  async function handleQueueToggle(scanId, btn) {
    const curStatus = queueStatusMap.get(scanId) || null;
    if (curStatus === "exported") return;
    const isQueued = curStatus === "pending" || curStatus === "skipped";
    btn.disabled = true;
    if (isQueued && onRemoveFromQueue) {
      btn.innerHTML = renderIconLabel("hourglass_top", "Menghapus...");
      const ok = await onRemoveFromQueue(scanId);
      if (ok) {
        queueStatusMap.delete(scanId);
        applyQueueBtnState(btn, null, true);
      } else {
        applyQueueBtnState(btn, curStatus, true);
      }
    } else if (onAddToQueue) {
      btn.innerHTML = renderIconLabel("hourglass_top", "Menambah...");
      const ok = await onAddToQueue(scanId);
      if (ok) {
        queueStatusMap.set(scanId, "pending");
        applyQueueBtnState(btn, "pending", true);
      } else {
        applyQueueBtnState(btn, null, true);
      }
    }
  }

  async function deleteSingleScan(scanId, btn) {
    if (!window.confirm(`Hapus riwayat scan #${scanId}?`)) return;
    btn.disabled = true;
    if (lastSyncEl) lastSyncEl.textContent = "";
    try {
      const res = await fetch(`/api/history/${Number(scanId)}`, { method: "DELETE" });
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        throw new Error(err.detail || `HTTP ${res.status}`);
      }
      if (activeRescanScanId === scanId) {
        closeRescanModal();
      }
      if (activeModalScanId === scanId) {
        closeSnapshotModal();
      }
      if (onRefreshRequested) {
        await onRefreshRequested();
      }
    } catch (err) {
      if (lastSyncEl) {
        lastSyncEl.textContent = `Gagal menghapus #${scanId}: ${err.message}`;
      }
      btn.disabled = false;
    }
  }

  historyBodyEl.addEventListener("click", (e) => {
    const delBtn = e.target.closest("button[data-delete-scan]");
    if (delBtn && !delBtn.disabled) {
      const scanId = Number(delBtn.dataset.deleteScan);
      if (!Number.isNaN(scanId)) {
        deleteSingleScan(scanId, delBtn);
      }
      return;
    }
    const queueBtn = e.target.closest("button[data-queue-add]");
    if (queueBtn && !queueBtn.disabled) {
      const scanId = Number(queueBtn.dataset.queueAdd);
      if (!Number.isNaN(scanId)) {
        handleQueueToggle(scanId, queueBtn);
      }
      return;
    }
    const rescanBtn = e.target.closest("button[data-rescan-id]");
    if (rescanBtn && !rescanBtn.disabled) {
      const scanId = Number(rescanBtn.dataset.rescanId);
      if (!Number.isNaN(scanId)) {
        openRescanModal(scanId, rescanBtn);
      }
      return;
    }
    const btn = e.target.closest("button[data-scan-id]");
    if (!btn || btn.disabled) return;
    const scanId = Number(btn.dataset.scanId);
    if (!Number.isNaN(scanId)) {
      openSnapshotModal(scanId, btn);
    }
  });

  if (modalRescanBtn) {
    modalRescanBtn.addEventListener("click", () => {
      if (activeModalScanId === null) return;
      openRescanModal(activeModalScanId, modalRescanBtn);
    });
  }

  if (modalQueueBtn) {
    modalQueueBtn.addEventListener("click", () => {
      if (activeModalScanId === null) return;
      handleQueueToggle(activeModalScanId, modalQueueBtn);
    });
  }

  modalCloseBtn.addEventListener("click", closeSnapshotModal);
  modalEl.addEventListener("click", (e) => {
    if (e.target.id === "snapshotModal") {
      closeSnapshotModal();
    }
  });

  if (rescanRerunBtn) {
    rescanRerunBtn.addEventListener("click", () => {
      if (activeRescanScanId === null) return;
      executeRescan(activeRescanScanId);
    });
  }
  if (rescanCloseBtn) {
    rescanCloseBtn.addEventListener("click", closeRescanModal);
  }
  if (rescanModalEl) {
    rescanModalEl.addEventListener("click", (e) => {
      if (e.target.id === "rescanModal") {
        closeRescanModal();
      }
    });
  }

  function syncQueueStatus(items = []) {
    queueStatusMap.clear();
    items.forEach((it) => {
      if (it && typeof it === "object") {
        queueStatusMap.set(Number(it.scan_id), it.status || "pending");
      } else {
        queueStatusMap.set(Number(it), "pending");
      }
    });

    historyBodyEl.querySelectorAll("button[data-queue-add]").forEach((btn) => {
      const sid = Number(btn.dataset.queueAdd);
      applyQueueBtnState(btn, queueStatusMap.get(sid) || null, true);
    });

    if (modalQueueBtn && activeModalScanId !== null) {
      const item = historyItemsMap.get(activeModalScanId);
      applyQueueBtnState(modalQueueBtn, queueStatusMap.get(activeModalScanId) || null, Boolean(item?.has_snapshot));
    }
  }

  return {
    updatePanel,
    renderError,
    openSnapshotModal,
    closeSnapshotModal,
    openRescanModal,
    closeRescanModal,
    syncQueueStatus,
  };
}