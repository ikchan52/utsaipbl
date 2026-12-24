import {
  bindImageFallback,
  escapeHtml,
  formatRejectReason,
  showImageElement,
} from "../core/utils.js?v=20261223b";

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

function sanitizeSlug(raw) {
  const tokens = String(raw || "").trim().split(/[\s_]+/).filter(Boolean);
  return tokens
    .map((tok) => {
      const cleaned = tok.replace(/[^A-Za-z0-9-]+/g, "").replace(/^-+|-+$/g, "");
      if (!cleaned) return "";
      return cleaned[0].toUpperCase() + cleaned.slice(1);
    })
    .filter(Boolean)
    .join("")
    .slice(0, 40);
}

function normalizeVolumeMl(raw) {
  const digits = String(raw ?? "").replace(/[^0-9]/g, "");
  if (!digits) return null;
  const num = Number(digits);
  return num >= 1 && num <= 10000 ? num : null;
}

function resolveTargetClass(tag) {
  if (tag.is_bg) return null;
  if (tag.is_green) return "HIJAU";
  if (tag.is_capped) return "TUTUP";
  return tag.size || null;
}

function buildBaseStem(tag) {
  if (tag.is_bg) return "BG";
  const parts = [resolveTargetClass(tag) || "UNLABELED"];
  const slug = sanitizeSlug(tag.bottle_name);
  const vol = normalizeVolumeMl(tag.volume_ml);
  if (slug) parts.push(slug);
  if (vol !== null) parts.push(`${vol}ml`);
  return parts.join("_");
}

function buildExportFilename(tag, maxSequences = {}) {
  const base = buildBaseStem(tag);
  const nextNum = Number(maxSequences[base] || 0) + 1;
  return `${base}_${String(nextNum).padStart(3, "0")}.jpg`;
}

export function initQueueModule({ onQueueChanged, onQueueSynced }) {
  let queueItems = [];
  let maxSequences = {};
  let labelStudioConfigured = false;
  let settings = {
    auto_queue_esp: true,
    auto_queue_uncertain: true,
    auto_queue_green: true,
  };
  let statusFilter = "pending";
  let lastUndoAction = null;
  let activeTagScanId = null;
  let lastTagTriggerEl = null;
  let draftTag = {
    bottle_name: "",
    volume_ml: null,
    size: null,
    is_green: false,
    is_capped: false,
    is_bg: false,
  };

  const gridEl = document.getElementById("queueGrid");
  const filterEl = document.getElementById("queueStatusFilter");
  const refreshBtn = document.getElementById("queueRefreshBtn");
  const exportBtn = document.getElementById("queueExportBtn");
  const pushLsBtn = document.getElementById("queuePushLsBtn");
  const undoBtn = document.getElementById("queueUndoBtn");
  const includeLabelsEl = document.getElementById("queueIncludeLabels");
  const feedbackEl = document.getElementById("queueFeedback");
  const navBadgeEl = document.getElementById("navQueueBadge");

  const toggleEspEl = document.getElementById("queueToggleEsp");
  const toggleUncertainEl = document.getElementById("queueToggleUncertain");
  const toggleGreenEl = document.getElementById("queueToggleGreen");

  // 2-column Tag Modal elements
  const tagModalEl = document.getElementById("queueTagModal");
  const tagModalTitleEl = document.getElementById("queueTagModalTitle");
  const tagPredBadgeEl = document.getElementById("queueTagPredBadge");
  const tagCloseBtn = document.getElementById("queueTagCloseBtn");
  const tagForm = document.getElementById("queueTagForm");
  const tagNameInput = document.getElementById("queueTagNameInput");
  const tagVolumeInput = document.getElementById("queueTagVolumeInput");
  const tagVolChips = document.getElementById("queueTagVolChips");
  const tagIsGreenEl = document.getElementById("queueTagIsGreen");
  const tagIsBgEl = document.getElementById("queueTagIsBg");
  const tagSizeGroup = document.getElementById("queueTagSizeGroup");
  const tagCapGroup = document.getElementById("queueTagCapGroup");
  const tagPreviewClassEl = document.getElementById("queueTagPreviewClass");
  const tagPreviewFileEl = document.getElementById("queueTagPreviewFile");
  const tagSaveBtn = document.getElementById("queueTagSaveBtn");
  const tagSaveNextBtn = document.getElementById("queueTagSaveNextBtn");

  bindImageFallback("queueTagImg", "queueTagImgEmpty", "queueTagViewport");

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

  function formatTagSummary(tag = {}) {
    if (tag.is_bg) return "BG";
    const cls = tag.target_class || "Belum dipilih";
    const slug = sanitizeSlug(tag.bottle_name);
    const vol = normalizeVolumeMl(tag.volume_ml);
    const parts = [cls];
    if (slug) parts.push(slug);
    if (vol !== null) parts.push(`${vol}ml`);
    return parts.join("_");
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
      const tag = item.tag || {};
      const tagLabel = formatTagSummary(tag);
      const tagBadgeCls = tag.tagged ? "pass" : "wait";

      const actionBtn = item.status === "pending"
        ? `<div class="queue-row">
             <button type="button" class="btn btn-primary btn-xs" style="flex:1" data-queue-action="tag" data-scan-id="${sid}">Tag</button>
             <button type="button" class="btn btn-outline btn-xs" style="flex:1" data-queue-action="skip" data-scan-id="${sid}">Lewati</button>
             <button type="button" class="btn btn-error btn-outline btn-xs" data-queue-action="remove" data-scan-id="${sid}" title="Keluarkan dari antrean">Batal</button>
           </div>`
        : `<div class="queue-row">
             <button type="button" class="btn btn-outline btn-xs" style="flex:1" data-queue-action="tag" data-scan-id="${sid}">Tag</button>
             <button type="button" class="btn btn-outline btn-xs" style="flex:1" data-queue-action="restore" data-scan-id="${sid}">Kembalikan</button>
             <button type="button" class="btn btn-error btn-outline btn-xs" data-queue-action="remove" data-scan-id="${sid}" title="Keluarkan dari antrean">Batal</button>
           </div>`;

      const thumbHtml = item.has_snapshot
        ? `<button type="button" class="queue-thumb-btn" data-queue-action="tag" data-scan-id="${sid}" aria-label="Tag foto scan ${sid}">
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
            <div class="queue-row">
              <span class="badge badge-sm ${tagBadgeCls}">${escapeHtml(tagLabel)}</span>
              <span class="mono" style="font-size:11px;color:var(--ink-3);">${confPct}</span>
            </div>
            <div class="queue-sub">${escapeHtml(reasonLabel)} | ${escapeHtml(rejectLabel)}</div>
            <div style="margin-top:4px;">
              ${actionBtn}
            </div>
          </div>
        </article>`;
    }).join("");
  }

  function syncTagFormUi() {
    if (!tagModalEl) return;
    tagIsGreenEl.checked = Boolean(draftTag.is_green);
    tagIsBgEl.checked = Boolean(draftTag.is_bg);

    const disableBottleFields = Boolean(draftTag.is_bg);
    tagNameInput.disabled = disableBottleFields;
    tagVolumeInput.disabled = disableBottleFields;
    tagIsGreenEl.disabled = disableBottleFields;

    if (tagVolChips) {
      const currentVol = normalizeVolumeMl(draftTag.volume_ml);
      tagVolChips.querySelectorAll("button[data-tag-vol]").forEach((btn) => {
        const selected = !disableBottleFields && currentVol === Number(btn.dataset.tagVol);
        btn.disabled = disableBottleFields;
        btn.classList.toggle("btn-primary", selected);
        btn.classList.toggle("btn-outline", !selected);
      });
    }

    tagSizeGroup.querySelectorAll("button[data-tag-size]").forEach((btn) => {
      const selected = !disableBottleFields && draftTag.size === btn.dataset.tagSize;
      btn.disabled = disableBottleFields;
      btn.classList.toggle("btn-primary", selected);
      btn.classList.toggle("btn-outline", !selected);
      btn.setAttribute("aria-pressed", String(selected));
    });

    tagCapGroup.querySelectorAll("button[data-tag-cap]").forEach((btn) => {
      const isTrue = btn.dataset.tagCap === "true";
      const selected = !disableBottleFields && Boolean(draftTag.is_capped) === isTrue;
      btn.disabled = disableBottleFields;
      btn.classList.toggle("btn-primary", selected);
      btn.classList.toggle("btn-outline", !selected);
      btn.setAttribute("aria-pressed", String(selected));
    });

    const targetCls = resolveTargetClass(draftTag);
    if (draftTag.is_bg) {
      tagPreviewClassEl.textContent = "BG (0 box / kosong)";
    } else if (draftTag.is_green && draftTag.is_capped) {
      tagPreviewClassEl.textContent = "HIJAU (prioritas di atas TUTUP)";
    } else {
      tagPreviewClassEl.textContent = targetCls || "Pilih ukuran / HIJAU / BG";
    }
    tagPreviewFileEl.textContent = activeTagScanId
      ? buildExportFilename(draftTag, maxSequences)
      : "-";
  }

  function openTagModal(scanId, triggerEl) {
    const item = queueItems.find((it) => Number(it.scan_id) === Number(scanId));
    if (!item || !tagModalEl) return;

    activeTagScanId = Number(item.scan_id);
    lastTagTriggerEl = triggerEl || document.activeElement;
    const tag = item.tag || {};
    draftTag = {
      bottle_name: tag.bottle_name || "",
      volume_ml: normalizeVolumeMl(tag.volume_ml),
      size: tag.size || null,
      is_green: Boolean(tag.is_green),
      is_capped: Boolean(tag.is_capped),
      is_bg: Boolean(tag.is_bg),
    };
    tagNameInput.value = draftTag.bottle_name;
    tagVolumeInput.value = draftTag.volume_ml ?? "";

    const confPct = `${(Number(item.pred_conf || 0) * 100).toFixed(1)}%`;
    tagModalTitleEl.textContent = `Tag Foto Scan #${activeTagScanId}`;
    tagPredBadgeEl.textContent = `AI: ${item.pred_label || "-"} (${confPct})`;

    showImageElement(
      document.getElementById("queueTagImg"),
      document.getElementById("queueTagImgEmpty"),
      document.getElementById("queueTagViewport"),
      `/api/history/${activeTagScanId}/image/raw?t=${Date.now()}`
    );

    syncTagFormUi();
    tagModalEl.hidden = false;
    tagNameInput.focus();
  }

  function closeTagModal() {
    if (!tagModalEl || tagModalEl.hidden) return;
    tagModalEl.hidden = true;
    activeTagScanId = null;
    if (lastTagTriggerEl && document.contains(lastTagTriggerEl)) {
      lastTagTriggerEl.focus();
    }
    lastTagTriggerEl = null;
  }

  async function saveActiveTag({ advanceNext = false } = {}) {
    if (activeTagScanId === null) return;
    const savedId = activeTagScanId;
    draftTag.bottle_name = tagNameInput.value.trim();
    draftTag.volume_ml = normalizeVolumeMl(tagVolumeInput.value);

    tagSaveBtn.disabled = true;
    tagSaveNextBtn.disabled = true;
    try {
      const res = await fetch(`/api/queue/${savedId}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ tag: draftTag }),
      });
      const data = await res.json();
      if (!res.ok) {
        throw new Error(data.detail || `HTTP ${res.status}`);
      }
      updateSummary(data.summary);
      setFeedback(`Tag scan #${savedId} tersimpan (${data.item?.tag?.export_stem || savedId}.jpg).`);
      await fetchQueue();

      if (advanceNext) {
        const pendingItems = queueItems.filter((it) => it.status === "pending");
        const curIdx = pendingItems.findIndex((it) => Number(it.scan_id) === savedId);
        const nextItem = curIdx >= 0
          ? pendingItems[curIdx + 1]
          : pendingItems.find((it) => Number(it.scan_id) !== savedId);
        if (nextItem) {
          openTagModal(Number(nextItem.scan_id), null);
        } else {
          closeTagModal();
          setFeedback(`Semua foto pending sudah di-review (terakhir #${savedId}).`);
        }
      } else {
        closeTagModal();
      }
    } catch (err) {
      setFeedback(`Gagal menyimpan tag #${savedId}: ${err.message}`, "error");
    } finally {
      tagSaveBtn.disabled = false;
      tagSaveNextBtn.disabled = false;
    }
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
      maxSequences = data.max_sequences && typeof data.max_sequences === "object" ? data.max_sequences : {};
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

  // Event bindings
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

      if (action === "tag") {
        openTagModal(scanId, btn);
      } else if (action === "skip") {
        setItemStatus(scanId, "skipped");
      } else if (action === "restore") {
        setItemStatus(scanId, "pending");
      } else if (action === "remove") {
        removeFromQueue(scanId);
      }
    });
  }

  // Tag Modal bindings
  if (tagCloseBtn) tagCloseBtn.addEventListener("click", closeTagModal);
  if (tagModalEl) {
    tagModalEl.addEventListener("click", (e) => {
      if (e.target.id === "queueTagModal") closeTagModal();
    });
  }
  if (tagNameInput) {
    tagNameInput.addEventListener("input", () => {
      draftTag.bottle_name = tagNameInput.value;
      syncTagFormUi();
    });
  }
  if (tagVolumeInput) {
    tagVolumeInput.addEventListener("input", () => {
      draftTag.volume_ml = normalizeVolumeMl(tagVolumeInput.value);
      syncTagFormUi();
    });
  }
  if (tagVolChips) {
    tagVolChips.addEventListener("click", (e) => {
      const btn = e.target.closest("button[data-tag-vol]");
      if (!btn || btn.disabled) return;
      draftTag.volume_ml = Number(btn.dataset.tagVol);
      tagVolumeInput.value = String(draftTag.volume_ml);
      syncTagFormUi();
    });
  }
  if (tagIsGreenEl) {
    tagIsGreenEl.addEventListener("change", () => {
      draftTag.is_green = tagIsGreenEl.checked;
      syncTagFormUi();
    });
  }
  if (tagIsBgEl) {
    tagIsBgEl.addEventListener("change", () => {
      draftTag.is_bg = tagIsBgEl.checked;
      if (draftTag.is_bg) {
        draftTag.is_green = false;
        draftTag.is_capped = false;
        draftTag.size = null;
        draftTag.volume_ml = null;
        tagVolumeInput.value = "";
      }
      syncTagFormUi();
    });
  }
  if (tagSizeGroup) {
    tagSizeGroup.addEventListener("click", (e) => {
      const btn = e.target.closest("button[data-tag-size]");
      if (!btn || btn.disabled) return;
      draftTag.size = btn.dataset.tagSize;
      syncTagFormUi();
    });
  }
  if (tagCapGroup) {
    tagCapGroup.addEventListener("click", (e) => {
      const btn = e.target.closest("button[data-tag-cap]");
      if (!btn || btn.disabled) return;
      draftTag.is_capped = btn.dataset.tagCap === "true";
      syncTagFormUi();
    });
  }
  if (tagForm) {
    tagForm.addEventListener("submit", (e) => {
      e.preventDefault();
      saveActiveTag({ advanceNext: false });
    });
  }
  if (tagSaveNextBtn) {
    tagSaveNextBtn.addEventListener("click", () => {
      saveActiveTag({ advanceNext: true });
    });
  }

  return {
    fetchQueue,
    addToQueue,
    removeFromQueue,
    updateBadgeFromStatus,
    closeTagModal,
  };
}
