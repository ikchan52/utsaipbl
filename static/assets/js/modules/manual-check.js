import {
  formatEngineShort,
  formatVerdictSummary,
  hideImageElement,
  showImageElement,
} from "../core/utils.js?v=20261223b";

export function initManualCheck({ onUploadSuccess }) {
  let selectedFile = null;
  let localPreviewUrl = null;

  const fileInput = document.getElementById("manualFileInput");
  const dropzone = document.getElementById("dropzone");
  const dropzoneTitle = document.getElementById("dropzoneTitle");
  const runBtn = document.getElementById("manualRunBtn");
  const resetBtn = document.getElementById("manualResetBtn");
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

  function reset() {
    selectedFile = null;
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
      const inferenceMs = Number(res.headers.get("X-Inference-Ms") || 0);

      if (onUploadSuccess) {
        await onUploadSuccess();
      }

      const verdict = document.getElementById("manualVerdict");
      const verdictText = document.getElementById("manualVerdictText");
      const verdictInfo = formatVerdictSummary(payload);
      verdict.className = `verdict-chip ${verdictInfo.variant}`;
      verdictText.textContent = verdictInfo.text;

      const confPct = Math.max(0, Math.min(100, (payload.confidence || 0) * 100));
      document.getElementById("manualConfText").textContent = `${confPct.toFixed(2)}%`;

      const confBar = document.getElementById("manualConfBar");
      confBar.style.width = `${confPct}%`;
      confBar.style.backgroundColor = payload.decision === "accept"
        ? "var(--pass-ink)"
        : (confPct > 0 ? "var(--wait-ink)" : "var(--ink-secondary)");

      const displayMs = inferenceMs > 0 ? inferenceMs : roundTripMs;
      const scanLabel = scanId ? `Scan #${scanId}` : "Manual Scan";
      document.getElementById("manualLatency").textContent = `${displayMs.toFixed(1)} ms`;
      document.getElementById("manualMeta").textContent =
        `${scanLabel} | ${payload.action || "-"} | ${selectedFile.name}`;

      document.getElementById("manualBottleSize").textContent = payload.bottle_size || "-";
      document.getElementById("manualBottleCount").textContent = payload.bottle_count ?? 0;
      document.getElementById("manualHasCap").textContent = payload.bottle_detected
        ? (payload.has_cap ? "Bertutup" : "Terbuka")
        : "-";
      document.getElementById("manualDetectionType").textContent =
        formatEngineShort(payload.detection_type);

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
}
