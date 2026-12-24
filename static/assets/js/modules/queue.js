import { escapeHtml, formatRejectReason } from "../core/utils.js?v=20261223c";

const REASON_QUEUED_MAP = {
  manual: "Manual",
  esp_auto: "Auto ESP32-CAM",
  low_conf: "Uncertain (<85%)",
  green: "Botol Hijau",
};

const STATUS_BADGE_MAP = {
  pending: { cls: "info", label: "Menunggu" },
  exported: { cls: "pass", label: "Diekspor" },
  skipped: { cls: "wait", label: "Dilewati" },
};

export function initQueueModule({ onOpenSnapshot, onQueueChanged, onQueueSynced }) {
  let queueItems = [];
  let labelStudioConfigured = false;
  let settings = {
    auto_queue_esp: true,
    auto_queue_uncertain: true,
    auto_queue_green: true,
  };
  let statusFilter = "pending";

  const gridEl = document.getElementById("queueGrid");
  const filterEl = document.getElementById("queueStatusFilter");
  const refreshBtn = document.getElementById("queueRefreshBtn");
  const exportBtn = document.getElementById("queueExportBtn");
  const pushLsBtn = document.getElementById("queuePushLsBtn");
  const undoBtn = document.getElementById("queueUndoBtn");
  const includeLabelsEl = document.getElementById("queueIncludeLabels");
  const feedbackEl = document.getElementById("queueFeedback");
  const navBadgeEl = document.getElementById("navQueueBadge");
  let lastUndoAction = null;

  const toggleEspEl = document.getElementById("queueToggleEsp");
  const toggleUncertainEl = document.getElementById("queueToggleUncertain");
  const toggleGreenEl = document.getElementById("queueToggleGreen");

  function setFeedback(text, variant = "") {
    if (!feedbackEl) return;
    feedbackEl.className = "copy-feedback";
    if (!text) {
      feedbackEl.textContent = "";
      return;
    }
    if (variant === "error") {
      feedbackEl.classList.add("error");
    }
    feedbackEl.textContent = text;
  }

  function showUndo(scanId, prevStatus) {
    lastUndoAction = { scanId: Number(scanId), prevStatus };
    if (undoBtn) {
      undoBtn.textContent = `Undo (#${scanId})`;
      undoBtn.hidden = false;
    }
  }

  function clearUndo() {
    lastUndoAction = null;
    if (undoBtn) {
      undoBtn.hidden = true;
      undoBtn.textContent = "Undo";
    }
  }

  function updateSummary(summary = {}) {
    const total = summary.total ?? 0;
    const pending = summary.pending ?? 0;
    const exported = summary.exported ?? 0;
    const skipped = summary.skipped ?? 0;

    document.getElementById("queueStatTotal").textContent = total;
    document.getElementById("queueStatPending").textContent = pending;
    document.getElementById("queueStatExported").textContent = exported;
    document.getElementById("queueStatSkipped").textContent = skipped;

    if (navBadgeEl) {
      navBadgeEl.textContent = pending > 0 ? String(pending) : "";
      navBadgeEl.hidden = pending <= 0;
    }
    if (exportBtn) {
      exportBtn.disabled = pending <= 0;
    }
    if (pushLsBtn) {
      pushLsBtn.disabled = !labelStudioConfigured || pending <= 0;
      pushLsBtn.title = labelStudioConfigured
        ? "Kirim semua foto pending ke Label Studio"
        : "Isi LABEL_STUDIO_URL, LABEL_STUDIO_PROJECT_ID, dan LABEL_STUDIO_API_TOKEN di .env";
    }
  }

  function syncSettingsUi() {
    if (toggleEspEl) toggleEspEl.checked = Boolean(settings.auto_queue_esp);
    if (toggleUncertainEl) toggleUncertainEl.checked = Boolean(settings.auto_queue_uncertain);
    if (toggleGreenEl) toggleGreenEl.checked = Boolean(settings.auto_queue_green);
  }

  function renderGrid() {
    if (!gridEl) return;
    const filtered = statusFilter === "all"
      ? queueItems
      : queueItems.filter((item) => item.status === statusFilter);

    if (queueItems.length === 0) {
      gridEl.innerHTML = `
        <div class="queue-empty">
          Belum ada foto di antrean. Aktifkan auto-queue atau klik <strong>+ Antrean</strong> dari menu Riwayat Scan.
        </div>`;
      return;
    }

    if (filtered.length === 0) {
      gridEl.innerHTML = `
        <div class="queue-empty">
          Tidak ada item pada filter status ini.
        </div>`;
      return;
    }

    gridEl.innerHTML = filtered.map((item) => {
      const sid = Number(item.scan_id);
      const badge = STATUS_BADGE_MAP[item.status] || { cls: "info", label: item.status };
      const reasonLabel = REASON_QUEUED_MAP[item.reason_queued] || item.reason_queued || "-";
      const confPct = `${(Number(item.pred_conf || 0) * 100).toFixed(1)}%`;
      const rejectLabel = item.reject_reason ? formatRejectReason(item.reject_reason) : "Accept";
      const boxCount = Array.isArray(item.yolo_boxes) ? item.yolo_boxes.length : 0;

      const actionBtn = item.status === "pending"
        ? `<div class="queue-row">
             <button type="button" class="btn btn-outline btn-xs" style="flex:1" data-queue-action="skip" data-scan-id="${sid}">Lewati</button>
             <button type="button" class="btn btn-error btn-outline btn-xs" style="flex:1" data-queue-action="remove" data-scan-id="${sid}" title="Keluarkan dari antrean">Batal</button>
           </div>`
        : `<div class="queue-row">
             <button type="button" class="btn btn-outline btn-xs" style="flex:1" data-queue-action="restore" data-scan-id="${sid}">Kembalikan</button>
             <button type="button" class="btn btn-error btn-outline btn-xs" style="flex:1" data-queue-action="remove" data-scan-id="${sid}" title="Keluarkan dari antrean">Batal</button>
           </div>`;

      const thumbHtml = item.has_snapshot
        ? `<button type="button" class="queue-thumb-btn" data-queue-action="preview" data-scan-id="${sid}" aria-label="Lihat detail foto scan ${sid}">
             <img src="/api/history/${sid}/image/raw" width="320" height="240" loading="lazy" alt="Foto asli scan ${sid}" />
           </button>`
        : `<div class="queue-thumb-missing">Foto tidak ada</div>`;

      return `
        <article class="queue-card">
          ${thumbHtml}
          <div class="queue-card-body">
            <div class="queue-row">
              <span class="mono" style="font-size:12.5px;font-weight:700;">#${sid}</span>
              <span class="badge badge-sm ${badge.cls}">${badge.label}</span>
            </div>
            <div class="queue-row" style="font-size:12px;font-weight:600;color:var(--ink-2);">
              <span>${escapeHtml(item.pred_label || "-")} (${confPct})</span>
              <span class="mono">${boxCount} box</span>
            </div>
            <div class="queue-sub">${escapeHtml(reasonLabel)} | ${escapeHtml(rejectLabel)}</div>
            <div style="margin-top:4px;">
              ${actionBtn}
            </div>
          </div>
        </article>`;
    }).join("");
  }

  async function fetchQueue() {
    if (refreshBtn) {
      refreshBtn.disabled = true;
      refreshBtn.textContent = "Memuat...";
    }
    try {
      const res = await fetch("/api/queue?status=all", { cache: "no-store" });
      if (!res.ok) {
        throw new Error(`HTTP ${res.status}`);
      }
      const data = await res.json();
      queueItems = Array.isArray(data.items) ? data.items : [];
      labelStudioConfigured = Boolean(data.label_studio_configured);
      if (data.settings) {
        settings = data.settings;
        syncSettingsUi();
      }
      updateSummary(data.summary);
      renderGrid();
      if (onQueueSynced) {
        onQueueSynced(queueItems.map((it) => Number(it.scan_id)));
      }
    } catch (_err) {
      setFeedback("Gagal memuat antrean dari server.", "error");
      if (gridEl && queueItems.length === 0) {
        gridEl.innerHTML = `
          <div class="queue-empty error">
            Gagal memuat antrean. Pastikan server berjalan lalu klik Muat Ulang.
          </div>`;
      }
    } finally {
      if (refreshBtn) {
        refreshBtn.disabled = false;
        refreshBtn.textContent = "Muat Ulang";
      }
    }
  }

  async function saveSettings() {
    const nextSettings = {
      auto_queue_esp: Boolean(toggleEspEl && toggleEspEl.checked),
      auto_queue_uncertain: Boolean(toggleUncertainEl && toggleUncertainEl.checked),
      auto_queue_green: Boolean(toggleGreenEl && toggleGreenEl.checked),
    };
    try {
      const res = await fetch("/api/queue/settings", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(nextSettings),
      });
      if (!res.ok) {
        throw new Error(`HTTP ${res.status}`);
      }
      const data = await res.json();
      settings = data.settings || nextSettings;
      setFeedback("Pengaturan auto-queue tersimpan.");
    } catch (_err) {
      setFeedback("Gagal menyimpan pengaturan auto-queue.", "error");
      syncSettingsUi();
    }
  }

  async function addToQueue(scanId) {
    try {
      const res = await fetch(`/api/queue/${Number(scanId)}`, { method: "POST" });
      const data = await res.json();
      if (!res.ok) {
        throw new Error(data.detail || `HTTP ${res.status}`);
      }
      updateSummary(data.summary);
      setFeedback(`Scan #${scanId} masuk antrean.`);
      if (onQueueChanged) onQueueChanged();
      await fetchQueue();
      return true;
    } catch (err) {
      setFeedback(`Gagal menambahkan scan #${scanId}: ${err.message}`, "error");
      return false;
    }
  }

  async function removeFromQueue(scanId) {
    try {
      const res = await fetch(`/api/queue/${Number(scanId)}`, { method: "DELETE" });
      const data = await res.json();
      if (!res.ok) {
        throw new Error(data.detail || `HTTP ${res.status}`);
      }
      updateSummary(data.summary);
      setFeedback(`Scan #${scanId} dikeluarkan dari antrean.`);
      if (onQueueChanged) onQueueChanged();
      await fetchQueue();
      return true;
    } catch (err) {
      setFeedback(`Gagal mengeluarkan scan #${scanId}: ${err.message}`, "error");
      return false;
    }
  }

  async function setItemStatus(scanId, nextStatus, { fromUndo = false } = {}) {
    const existing = queueItems.find((it) => Number(it.scan_id) === Number(scanId));
    const prevStatus = existing ? existing.status : null;
    try {
      const res = await fetch(`/api/queue/${Number(scanId)}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ status: nextStatus }),
      });
      const data = await res.json();
      if (!res.ok) {
        throw new Error(data.detail || `HTTP ${res.status}`);
      }
      updateSummary(data.summary);
      if (fromUndo) {
        clearUndo();
        setFeedback(`Scan #${scanId} dibatalkan (kembali ke ${nextStatus}).`);
      } else {
        if (prevStatus && prevStatus !== nextStatus) {
          showUndo(scanId, prevStatus);
        }
        setFeedback(
          nextStatus === "skipped"
            ? `Scan #${scanId} dilewati.`
            : `Scan #${scanId} dikembalikan ke antrean.`
        );
      }
      await fetchQueue();
    } catch (err) {
      setFeedback(`Gagal memperbarui scan #${scanId}: ${err.message}`, "error");
    }
  }

  async function exportZip() {
    const includeLabels = includeLabelsEl ? includeLabelsEl.checked : true;
    if (exportBtn) {
      exportBtn.disabled = true;
      exportBtn.textContent = "Mengekspor...";
    }
    setFeedback("");
    try {
      const res = await fetch(`/api/queue/export?include_labels=${includeLabels}`, {
        cache: "no-store",
      });
      if (!res.ok) {
        const errBody = await res.json().catch(() => ({}));
        throw new Error(errBody.detail || `HTTP ${res.status}`);
      }
      const blob = await res.blob();
      const disposition = res.headers.get("Content-Disposition") || "";
      const match = disposition.match(/filename="([^"]+)"/);
      const filename = match ? match[1] : "rvm_queue.zip";
      const exportedCount = res.headers.get("X-Exported-Count") || "0";

      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = filename;
      document.body.appendChild(link);
      link.click();
      document.body.removeChild(link);
      URL.revokeObjectURL(url);

      setFeedback(`${exportedCount} foto diekspor ke ${filename}.`);
      await fetchQueue();
    } catch (err) {
      setFeedback(`Gagal ekspor ZIP: ${err.message}`, "error");
    } finally {
      if (exportBtn) {
        exportBtn.textContent = "Ekspor ZIP";
      }
    }
  }

  async function pushToLabelStudio() {
    const includeLabels = includeLabelsEl ? includeLabelsEl.checked : true;
    if (pushLsBtn) {
      pushLsBtn.disabled = true;
      pushLsBtn.textContent = "Mengirim...";
    }
    setFeedback("");
    try {
      const res = await fetch(`/api/queue/push-label-studio?include_labels=${includeLabels}`, {
        method: "POST",
      });
      const data = await res.json();
      if (!res.ok) {
        throw new Error(data.detail || `HTTP ${res.status}`);
      }
      updateSummary(data.summary);
      setFeedback(`${data.pushed_count} foto dikirim ke Label Studio.`);
      await fetchQueue();
    } catch (err) {
      setFeedback(`Gagal push ke Label Studio: ${err.message}`, "error");
    } finally {
      if (pushLsBtn) {
        pushLsBtn.textContent = "Push Label Studio";
        const pendingCount = Number(document.getElementById("queueStatPending").textContent || 0);
        pushLsBtn.disabled = !labelStudioConfigured || pendingCount <= 0;
      }
    }
  }

  function updateBadgeFromStatus(pendingCount) {
    const count = Number(pendingCount || 0);
    if (navBadgeEl) {
      navBadgeEl.textContent = count > 0 ? String(count) : "";
      navBadgeEl.hidden = count <= 0;
    }
  }

  if (filterEl) {
    filterEl.addEventListener("change", () => {
      statusFilter = filterEl.value;
      renderGrid();
    });
  }
  if (refreshBtn) refreshBtn.addEventListener("click", fetchQueue);
  if (exportBtn) exportBtn.addEventListener("click", exportZip);
  if (pushLsBtn) pushLsBtn.addEventListener("click", pushToLabelStudio);
  if (undoBtn) {
    undoBtn.addEventListener("click", () => {
      if (!lastUndoAction) return;
      const { scanId, prevStatus } = lastUndoAction;
      setItemStatus(scanId, prevStatus, { fromUndo: true });
    });
  }
  if (toggleEspEl) toggleEspEl.addEventListener("change", saveSettings);
  if (toggleUncertainEl) toggleUncertainEl.addEventListener("change", saveSettings);
  if (toggleGreenEl) toggleGreenEl.addEventListener("change", saveSettings);

  if (gridEl) {
    gridEl.addEventListener("click", (e) => {
      const btn = e.target.closest("button[data-queue-action]");
      if (!btn || btn.disabled) return;
      const action = btn.dataset.queueAction;
      const scanId = Number(btn.dataset.scanId);
      if (Number.isNaN(scanId)) return;

      if (action === "skip") {
        setItemStatus(scanId, "skipped");
      } else if (action === "restore") {
        setItemStatus(scanId, "pending");
      } else if (action === "remove") {
        removeFromQueue(scanId);
      } else if (action === "preview" && onOpenSnapshot) {
        onOpenSnapshot(scanId, btn);
      }
    });
  }

  return {
    fetchQueue,
    addToQueue,
    removeFromQueue,
    updateBadgeFromStatus,
  };
}
