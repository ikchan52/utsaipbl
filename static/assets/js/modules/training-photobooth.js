const SIZE_LIST = ["S", "M", "L", "XL"];

function sanitizeBottleSlug(rawName) {
  if (!rawName) return "";
  return String(rawName)
    .trim()
    .split(/[\s_]+/)
    .filter(Boolean)
    .map((tok) => tok.replace(/[^A-Za-z0-9-]+/g, "").replace(/^-+|-+$/g, ""))
    .filter(Boolean)
    .map((tok) => tok[0].toUpperCase() + tok.slice(1))
    .join("")
    .slice(0, 40);
}

function normalizeVolumeMl(raw) {
  const digits = String(raw || "").replace(/[^0-9]/g, "");
  if (!digits) return null;
  const val = Number(digits);
  return val >= 1 && val <= 10000 ? val : null;
}

export function initTrainingPhotoboothModule({ onQueueChanged } = {}) {
  let espOnline = false;
  let waiting = false;
  let hasPreview = false;
  let currentSaved = false;
  let saveBusy = false;
  let savedCount = 0;
  let timeoutTimer = null;
  let maxSequences = {};

  // Sticky tag state (preserved across shots of the same bottle)
  let tagState = {
    size: null,
    is_capped: false,
    is_green: false,
    is_bg: false,
  };

  const viewEl = document.getElementById("viewTraining");
  const phaseBadgeEl = document.getElementById("tpPhaseBadge");
  const savedCountEl = document.getElementById("tpSavedCount");
  const doneBtn = document.getElementById("tpDoneBtn");
  const readyStageEl = document.getElementById("tpReadyStage");
  const emptyTitleEl = document.getElementById("tpEmptyTitle");
  const captureBtn = document.getElementById("tpCaptureBtn");
  const captureLabelEl = document.getElementById("tpCaptureLabel");

  const tagStageEl = document.getElementById("tpTagStage");
  const previewImgEl = document.getElementById("tpPreviewImg");
  const metaBadgeEl = document.getElementById("tpMetaBadge");
  const feedbackEl = document.getElementById("tpFeedback");

  const tagFormEl = document.getElementById("tpTagForm");
  const nameInputEl = document.getElementById("tpTagNameInput");
  const volInputEl = document.getElementById("tpTagVolumeInput");
  const volChipsEl = document.getElementById("tpTagVolChips");
  const isGreenEl = document.getElementById("tpTagIsGreen");
  const isBgEl = document.getElementById("tpTagIsBg");
  const sizeGroupEl = document.getElementById("tpTagSizeGroup");
  const capGroupEl = document.getElementById("tpTagCapGroup");
  const previewClassEl = document.getElementById("tpTagPreviewClass");
  const previewFileEl = document.getElementById("tpTagPreviewFile");
  const retakeBtn = document.getElementById("tpRetakeBtn");
  const saveBtn = document.getElementById("tpSaveBtn");
  const saveNextBtn = document.getElementById("tpSaveNextBtn");

  function setFeedback(text, isError = false) {
    if (!feedbackEl) return;
    feedbackEl.textContent = text;
    feedbackEl.classList.toggle("error", isError);
  }

  function clearWaitTimer() {
    if (timeoutTimer !== null) {
      clearTimeout(timeoutTimer);
      timeoutTimer = null;
    }
  }

  async function refreshMaxSequences() {
    try {
      const res = await fetch("/api/queue?status=all", { cache: "no-store" });
      if (!res.ok) return;
      const data = await res.json();
      if (data && data.max_sequences && typeof data.max_sequences === "object") {
        maxSequences = data.max_sequences;
      }
      updateTagPreview();
    } catch (_err) {}
  }

  function resolveTargetClass() {
    if (tagState.is_bg) return "BG";
    if (tagState.is_green) return "HIJAU";
    if (tagState.is_capped) return "TUTUP";
    if (tagState.size && SIZE_LIST.includes(tagState.size)) return tagState.size;
    return null;
  }

  function updateTagPreview() {
    const isBg = Boolean(tagState.is_bg);
    if (sizeGroupEl) {
      sizeGroupEl.querySelectorAll("button[data-tp-size]").forEach((btn) => {
        const s = btn.dataset.tpSize;
        const active = !isBg && tagState.size === s;
        btn.disabled = isBg;
        btn.classList.toggle("btn-primary", active);
        btn.classList.toggle("btn-outline", !active);
      });
    }
    if (capGroupEl) {
      capGroupEl.querySelectorAll("button[data-tp-cap]").forEach((btn) => {
        const val = btn.dataset.tpCap === "true";
        const active = !isBg && tagState.is_capped === val;
        btn.disabled = isBg;
        btn.classList.toggle("btn-primary", active);
        btn.classList.toggle("btn-outline", !active);
      });
    }
    if (isGreenEl) {
      isGreenEl.disabled = isBg;
      isGreenEl.checked = !isBg && Boolean(tagState.is_green);
    }
    if (isBgEl) {
      isBgEl.checked = isBg;
    }

    const targetClass = resolveTargetClass();
    if (previewClassEl) {
      previewClassEl.textContent = targetClass || "Pilih ukuran / HIJAU / BG";
    }

    let base = "BG";
    if (!isBg) {
      const prefix = targetClass || "UNLABELED";
      const slug = sanitizeBottleSlug(nameInputEl ? nameInputEl.value : "");
      const vol = normalizeVolumeMl(volInputEl ? volInputEl.value : "");
      const parts = [prefix];
      if (slug) parts.push(slug);
      if (vol !== null) parts.push(`${vol}ml`);
      base = parts.join("_");
    }
    const nextNum = Number(maxSequences[base] || 0) + 1;
    const seq = String(nextNum).padStart(3, "0");
    if (previewFileEl) {
      previewFileEl.textContent = `${base}_${seq}.jpg`;
    }
  }

  function updateControls() {
    const showTagStage = hasPreview && !waiting;
    if (readyStageEl) readyStageEl.hidden = showTagStage;
    if (tagStageEl) tagStageEl.hidden = !showTagStage;
    if (doneBtn) doneBtn.hidden = !showTagStage;

    if (captureBtn) captureBtn.disabled = !espOnline || waiting;
    if (captureLabelEl) {
      captureLabelEl.textContent = waiting ? "Memotret..." : "Jepret 1x Foto";
    }
    if (emptyTitleEl) {
      if (waiting) emptyTitleEl.textContent = "Memotret...";
      else emptyTitleEl.textContent = espOnline ? "Siap memotret" : "ESP32-CAM offline";
    }

    if (retakeBtn) retakeBtn.disabled = !espOnline || waiting || saveBusy;
    if (saveBtn) {
      saveBtn.disabled = !hasPreview || saveBusy || currentSaved || waiting;
      saveBtn.textContent = saveBusy ? "Menyimpan..." : (currentSaved ? "Tersimpan" : "Simpan ke Antrean");
    }
    if (saveNextBtn) {
      saveNextBtn.disabled = !espOnline || !hasPreview || saveBusy || waiting;
      saveNextBtn.textContent = saveBusy ? "Menyimpan..." : "Simpan & Jepret Lagi";
    }

    if (phaseBadgeEl) {
      if (waiting) {
        phaseBadgeEl.textContent = "Memotret";
        phaseBadgeEl.className = "badge badge-warning";
      } else if (!espOnline) {
        phaseBadgeEl.textContent = "Offline";
        phaseBadgeEl.className = "badge badge-ghost";
      } else if (showTagStage) {
        phaseBadgeEl.textContent = currentSaved ? "Tersimpan" : "Tag Foto";
        phaseBadgeEl.className = currentSaved ? "badge badge-success" : "badge badge-info";
      } else {
        phaseBadgeEl.textContent = "Siap";
        phaseBadgeEl.className = "badge badge-ghost";
      }
    }
  }

  function resetToReady() {
    clearWaitTimer();
    waiting = false;
    hasPreview = false;
    currentSaved = false;
    setFeedback("", false);
    updateControls();
  }

  function buildTagPayload() {
    return {
      bottle_name: (nameInputEl ? nameInputEl.value : "").trim(),
      volume_ml: normalizeVolumeMl(volInputEl ? volInputEl.value : ""),
      size: tagState.is_bg ? null : tagState.size,
      is_green: tagState.is_bg ? false : Boolean(tagState.is_green),
      is_capped: tagState.is_bg ? false : Boolean(tagState.is_capped),
      is_bg: Boolean(tagState.is_bg),
    };
  }

  async function saveCurrentToQueue({ captureNext = false } = {}) {
    if (!hasPreview || saveBusy) return;
    if (currentSaved) {
      if (captureNext) startCapture();
      return;
    }
    saveBusy = true;
    setFeedback("", false);
    updateControls();
    try {
      const res = await fetch("/api/queue/from-preview", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ tag: buildTagPayload() }),
      });
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        throw new Error(err.detail || `HTTP ${res.status}`);
      }
      const data = await res.json();
      currentSaved = true;
      savedCount += 1;
      if (data && data.max_sequences && typeof data.max_sequences === "object") {
        maxSequences = data.max_sequences;
      }
      if (savedCountEl) savedCountEl.textContent = `${savedCount} tersimpan`;
      setFeedback(`Disimpan ke Antrean Anotasi (#${data.scan_id}).`, false);
      updateTagPreview();
      if (onQueueChanged) onQueueChanged();
      if (captureNext && espOnline) {
        saveBusy = false;
        await startCapture();
        return;
      }
    } catch (err) {
      setFeedback(`Gagal menyimpan: ${err.message}`, true);
    } finally {
      saveBusy = false;
      updateControls();
    }
  }

  async function startCapture() {
    if (!espOnline || waiting) return;
    clearWaitTimer();
    waiting = true;
    setFeedback("", false);
    updateControls();
    try {
      const res = await fetch("/api/esp/trigger?mode=preview", { method: "POST" });
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        throw new Error(err.detail || `HTTP ${res.status}`);
      }
      timeoutTimer = setTimeout(() => {
        if (waiting) {
          waiting = false;
          setFeedback("Waktu habis: belum ada foto dari ESP32-CAM.", true);
          updateControls();
        }
      }, 20000);
    } catch (err) {
      waiting = false;
      setFeedback(`Gagal mengirim perintah jepret: ${err.message}`, true);
      updateControls();
    }
  }

  function isWaitingOrActive() {
    return waiting || Boolean(viewEl && viewEl.classList.contains("active"));
  }

  function onPreviewReady() {
    clearWaitTimer();
    waiting = false;
    hasPreview = true;
    currentSaved = false;
    const now = new Date();
    const hh = String(now.getHours()).padStart(2, "0");
    const mm = String(now.getMinutes()).padStart(2, "0");
    const ss = String(now.getSeconds()).padStart(2, "0");
    if (previewImgEl) {
      previewImgEl.src = `/api/image/preview?t=${Date.now()}`;
    }
    if (metaBadgeEl) {
      metaBadgeEl.hidden = false;
      metaBadgeEl.textContent = `${hh}:${mm}:${ss}`;
    }
    setFeedback("", false);
    refreshMaxSequences();
    updateTagPreview();
    updateControls();
  }

  function render(data = {}) {
    espOnline = Boolean(data.esp && data.esp.established);
    updateControls();
  }

  if (captureBtn) captureBtn.addEventListener("click", startCapture);
  if (retakeBtn) retakeBtn.addEventListener("click", startCapture);
  if (doneBtn) doneBtn.addEventListener("click", resetToReady);
  if (saveNextBtn) saveNextBtn.addEventListener("click", () => saveCurrentToQueue({ captureNext: true }));
  if (tagFormEl) {
    tagFormEl.addEventListener("submit", (e) => {
      e.preventDefault();
      saveCurrentToQueue({ captureNext: false });
    });
  }

  if (nameInputEl) nameInputEl.addEventListener("input", updateTagPreview);
  if (volInputEl) volInputEl.addEventListener("input", updateTagPreview);
  if (volChipsEl) {
    volChipsEl.addEventListener("click", (e) => {
      const btn = e.target.closest("button[data-tp-vol]");
      if (!btn || !volInputEl) return;
      volInputEl.value = btn.dataset.tpVol || "";
      updateTagPreview();
    });
  }
  if (sizeGroupEl) {
    sizeGroupEl.addEventListener("click", (e) => {
      const btn = e.target.closest("button[data-tp-size]");
      if (!btn || tagState.is_bg) return;
      tagState.size = btn.dataset.tpSize || null;
      updateTagPreview();
    });
  }
  if (capGroupEl) {
    capGroupEl.addEventListener("click", (e) => {
      const btn = e.target.closest("button[data-tp-cap]");
      if (!btn || tagState.is_bg) return;
      tagState.is_capped = btn.dataset.tpCap === "true";
      updateTagPreview();
    });
  }
  if (isGreenEl) {
    isGreenEl.addEventListener("change", () => {
      tagState.is_green = Boolean(isGreenEl.checked);
      updateTagPreview();
    });
  }
  if (isBgEl) {
    isBgEl.addEventListener("change", () => {
      tagState.is_bg = Boolean(isBgEl.checked);
      updateTagPreview();
    });
  }

  document.addEventListener("keydown", (e) => {
    if (!viewEl || !viewEl.classList.contains("active")) return;
    const modalOpen = !document.getElementById("snapshotModal")?.hidden || !document.getElementById("queueTagModal")?.hidden;
    if (modalOpen) return;
    if (e.key === "Escape" && hasPreview && !waiting) {
      resetToReady();
      return;
    }
    if (e.code !== "Space") return;
    const tag = (e.target && e.target.tagName) ? e.target.tagName.toLowerCase() : "";
    if (tag === "input" || tag === "textarea" || tag === "select" || tag === "button") return;
    if (espOnline && !waiting) {
      e.preventDefault();
      startCapture();
    }
  });

  refreshMaxSequences();
  updateTagPreview();
  updateControls();

  return { render, onPreviewReady, isWaitingOrActive };
}
