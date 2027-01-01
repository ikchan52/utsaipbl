import {
  formatEngineShort,
  formatVerdictSummary,
  hideImageElement,
  showImageElement,
} from "../core/utils.js?v=20261229a";

export function initManualCheck({ onUploadSuccess, onAddToQueue, onRemoveFromQueue } = {}) {
  let selectedFile = null;
  let localPreviewUrl = null;
  let lastScanId = null;
  const queueStatusMap = new Map();

  const fileInput = document.getElementById("manualFileInput");
  const dropzone = document.getElementById("dropzone");
  const dropzoneTitle = document.getElementById("dropzoneTitle");
  const runBtn = document.getElementById("manualRunBtn");
  const resetBtn = document.getElementById("manualResetBtn");
  const queueBtn = document.getElementById("manualQueueBtn");
  const feedbackEl = document.getElementById("manualUploadFeedback");
  const previewImg = document.getElementById("manualLocalPreview");
  const previewEmpty = document.getElementById("manualLocalPlaceholder");
  const previewViewport = document.getElementById("manualLocalViewport");
  const uploadSection = document.getElementById("manualUploadSection");
  const resultSection = document.getElementById("manualResultSection");

  function setFeedback(message) {
    if (!message) {
      feedbackEl.textContent = "";
      feedbackEl.classList.remove("visible");
      return;
    }
    feedbackEl.textContent = message;
    feedbackEl.classList.add("visible");
  }

  function selectFile(file) {
    if (!file) return;
    selectedFile = file;
    setFeedback("");
    dropzoneTitle.textContent = file.name;
    runBtn.disabled = false;

    if (localPreviewUrl) {
      URL.revokeObjectURL(localPreviewUrl);
    }
    localPreviewUrl = URL.createObjectURL(file);
    showImageElement(previewImg, previewEmpty, previewViewport, localPreviewUrl);
  }

  function renderQueueBtn() {
    if (!queueBtn) return;
    if (!lastScanId) {
      queueBtn.hidden = true;
      return;
    }
    queueBtn.hidden = false;
    const status = queueStatusMap.get(lastScanId) || null;
    if (status === "exported") {
      queueBtn.classList.remove("btn-outline");
      queueBtn.classList.add("btn-exported");
      queueBtn.disabled = true;
      queueBtn.innerHTML = `<span class="ms-icon ms-icon-sm" aria-hidden="true">check_circle</span><span>Sudah Diekspor</span>`;
      return;
    }
    const isQueued = status === "pending" || status === "skipped";
    queueBtn.classList.remove("btn-exported");
    queueBtn.classList.add("btn-outline");
    queueBtn.disabled = false;
    queueBtn.innerHTML = isQueued
      ? `<span class="ms-icon ms-icon-sm" aria-hidden="true">remove_circle</span><span>Batal Antre</span>`
      : `<span class="ms-icon ms-icon-sm" aria-hidden="true">add_circle</span><span>Antrean</span>`;
  }

  function reset() {
    selectedFile = null;
    lastScanId = null;
    fileInput.value = "";
    if (localPreviewUrl) {
      URL.revokeObjectURL(localPreviewUrl);
      localPreviewUrl = null;
    }
    dropzoneTitle.textContent = "Pilih atau tarik gambar";
    runBtn.disabled = true;
    previewImg.removeAttribute("src");
    document.getElementById("manualResultRawImg").removeAttribute("src");
    document.getElementById("manualResultImg").removeAttribute("src");
    hideImageElement(previewImg, previewEmpty, previewViewport);
    setFeedback("");
    renderQueueBtn();

    resultSection.classList.remove("active");
    uploadSection.classList.add("active");
    dropzone.focus();
  }

  async function runCheck() {
    if (!selectedFile) return;

    runBtn.disabled = true;
    runBtn.textContent = "Memproses...";
    setFeedback("");

    const startedAt = performance.now();
    try {
      const bytes = await selectedFile.arrayBuffer();
      const res = await fetch("/upload", {
        method: "POST",
        headers: {
          "Content-Type": selectedFile.type || "application/octet-stream",
          "X-Scan-Source": "manual",
        },
        body: bytes,
      });
      const payload = await res.json();
      const roundTripMs = performance.now() - startedAt;

      if (!res.ok) {
        setFeedback(`Gagal memproses gambar: ${payload.detail || `HTTP ${res.status}`}`);
        return;
      }

      const scanIdHeader = res.headers.get("X-Scan-Id");
      const scanId = scanIdHeader ? Number(scanIdHeader) : null;
      lastScanId = scanId;
      renderQueueBtn();
      const inferenceMs = Number(res.headers.get("X-Inference-Ms") || 0);
      const modelNameHeader = (res.headers.get("X-Model-Name") || "").trim();
      const bottleDetected = typeof payload.bottle_detected === "boolean"
        ? payload.bottle_detected
        : (payload.bottle_count ?? 0) > 0;
      const detectionType = payload.detection_type
        || (bottleDetected ? (modelNameHeader || "best.pt") : "none");
      const enrichedPayload = {
        ...payload,
        bottle_detected: bottleDetected,
        detection_type: detectionType,
        action: payload.action || (payload.decision === "accept" ? "open_gate" : "reject_gate"),
      };

      if (onUploadSuccess) {
        await onUploadSuccess();
      }

      const verdict = document.getElementById("manualVerdict");
      const verdictText = document.getElementById("manualVerdictText");
      const verdictInfo = formatVerdictSummary(enrichedPayload);
      verdict.className = `verdict-chip ${verdictInfo.variant}`;
      verdictText.textContent = verdictInfo.text;

      const confPct = Math.max(0, Math.min(100, (payload.confidence || 0) * 100));
      document.getElementById("manualConfText").textContent = `${confPct.toFixed(2)}%`;

      const confBar = document.getElementById("manualConfBar");
      confBar.style.width = `${confPct}%`;
      const isHardReject = ["cap_detected", "green_bottle_detected", "multiple_bottles_detected"]
        .includes(payload.reject_reason);
      confBar.style.backgroundColor = payload.decision === "accept"
        ? "var(--pass-ink)"
        : (isHardReject ? "var(--fail-ink, #dc2626)" : (confPct > 0 ? "var(--wait-ink)" : "var(--ink-secondary)"));

      const displayMs = inferenceMs > 0 ? inferenceMs : roundTripMs;
      const scanLabel = scanId ? `Scan #${scanId}` : "Manual Scan";
      document.getElementById("manualLatency").textContent = `${displayMs.toFixed(1)} ms`;
      document.getElementById("manualMeta").textContent =
        `${scanLabel} | ${payload.decision || "-"} | ${selectedFile.name}`;

      document.getElementById("manualBottleSize").textContent = payload.bottle_size || "-";
      document.getElementById("manualBottleCount").textContent = payload.bottle_count ?? 0;
      document.getElementById("manualHasCap").textContent = bottleDetected
        ? (payload.has_cap ? "Bertutup" : "Terbuka")
        : "-";
      document.getElementById("manualDetectionType").textContent =
        formatEngineShort(detectionType);

      const cacheBust = Date.now();
      document.getElementById("manualResultRawImg").src =
        localPreviewUrl || (scanId ? `/api/history/${scanId}/image/raw?t=${cacheBust}` : "");
      document.getElementById("manualResultImg").src =
        scanId ? `/api/history/${scanId}/image/result?t=${cacheBust}` : "";
      document.getElementById("manualJsonBox").textContent = JSON.stringify(payload, null, 2);

      uploadSection.classList.remove("active");
      resultSection.classList.add("active");
    } catch (err) {
      setFeedback(`Gagal terhubung ke server: ${err.message}`);
    } finally {
      runBtn.disabled = false;
      runBtn.textContent = "Analisis Gambar";
    }
  }

  fileInput.addEventListener("change", (e) => {
    if (e.target.files && e.target.files[0]) {
      selectFile(e.target.files[0]);
    }
  });

  dropzone.addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      fileInput.click();
    }
  });

  dropzone.addEventListener("dragover", (e) => {
    e.preventDefault();
    dropzone.classList.add("dragover");
  });

  dropzone.addEventListener("dragleave", () => {
    dropzone.classList.remove("dragover");
  });

  dropzone.addEventListener("drop", (e) => {
    e.preventDefault();
    dropzone.classList.remove("dragover");
    if (e.dataTransfer.files && e.dataTransfer.files[0]) {
      selectFile(e.dataTransfer.files[0]);
    }
  });

  runBtn.addEventListener("click", runCheck);
  resetBtn.addEventListener("click", reset);

  if (queueBtn) {
    queueBtn.addEventListener("click", async () => {
      if (!lastScanId) return;
      const curStatus = queueStatusMap.get(lastScanId) || null;
      if (curStatus === "exported") return;
      const isQueued = curStatus === "pending" || curStatus === "skipped";
      queueBtn.disabled = true;
      if (isQueued && onRemoveFromQueue) {
        queueBtn.innerHTML = `<span class="ms-icon ms-icon-sm" aria-hidden="true">hourglass_top</span><span>Menghapus...</span>`;
        const ok = await onRemoveFromQueue(lastScanId);
        if (ok) queueStatusMap.delete(lastScanId);
      } else if (onAddToQueue) {
        queueBtn.innerHTML = `<span class="ms-icon ms-icon-sm" aria-hidden="true">hourglass_top</span><span>Menambah...</span>`;
        const ok = await onAddToQueue(lastScanId);
        if (ok) queueStatusMap.set(lastScanId, "pending");
      }
      renderQueueBtn();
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
    renderQueueBtn();
  }

  return { syncQueueStatus };
}
