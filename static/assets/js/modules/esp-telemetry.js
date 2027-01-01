import {
  escapeHtml,
  formatDecisionBadge,
  formatRejectReason,
} from "../core/utils.js?v=20261229a";

const TOTAL_SHOTS = 3;
const MIN_ACCEPT = 2;
const COUNTDOWN_SEC = 3;
const CAPTURE_TIMEOUT_MS = 45000;

export function initEspTelemetryModule({ onOpenSnapshot } = {}) {
  let phase = "ready"; // "ready" | "countdown" | "capturing" | "result"
  let espOnline = false;
  let baselineScanId = 0;
  let latestScanIdSeen = 0;
  let capturedScans = [];
  let countdownTimer = null;
  let captureStartedAt = 0;
  let viewMode = "raw"; // "raw" | "bbox"

  const phaseBadgeEl = document.getElementById("pbPhaseBadge");
  const viewToggleGroupEl = document.getElementById("pbViewToggleGroup");
  const viewRawBtn = document.getElementById("pbViewRawBtn");
  const viewBboxBtn = document.getElementById("pbViewBboxBtn");
  const resetBtn = document.getElementById("pbResetBtn");
  const doneBtn = document.getElementById("pbDoneBtn");
  const espViewEl = document.getElementById("viewEsp");

  const readyStageEl = document.getElementById("pbReadyStage");
  const readyBoxEl = document.getElementById("pbReadyBox");
  const readyIconWrapEl = document.getElementById("pbReadyIconWrap");
  const readyIconEl = document.getElementById("pbReadyIcon");
  const readyTitleEl = document.getElementById("pbReadyTitle");
  const readyDescEl = document.getElementById("pbReadyDesc");
  const triggerBtn = document.getElementById("espTriggerBtn");
  const triggerBtnLabel = document.getElementById("espTriggerBtnLabel");
  const previewBtn = document.getElementById("espPreviewBtn");
  const feedbackEl = document.getElementById("espTriggerFeedback");

  const previewStageEl = document.getElementById("pbPreviewStage");
  const previewWaitBoxEl = document.getElementById("pbPreviewWaitBox");
  const previewResultBoxEl = document.getElementById("pbPreviewResultBox");
  const previewImgEl = document.getElementById("pbPreviewImg");
  const previewMetaEl = document.getElementById("pbPreviewMeta");

  const captureStageEl = document.getElementById("pbCaptureStage");
  const countdownBoxEl = document.getElementById("pbCountdownBox");
  const countdownNumEl = document.getElementById("pbCountdownNum");
  const countdownLabelEl = document.getElementById("pbCountdownLabel");
  const progressBoxEl = document.getElementById("pbProgressBox");
  const progressTitleEl = document.getElementById("pbProgressTitle");
  const progressCountEl = document.getElementById("pbProgressCount");
  const progressGridEl = document.getElementById("pbProgressGrid");

  const resultStageEl = document.getElementById("pbResultStage");
  const verdictBannerEl = document.getElementById("pbVerdictBanner");
  const verdictIconEl = document.getElementById("pbVerdictIcon");
  const verdictTitleEl = document.getElementById("pbVerdictTitle");
  const verdictSubEl = document.getElementById("pbVerdictSub");
  const verdictScoreEl = document.getElementById("pbVerdictScore");
  const resultGridEl = document.getElementById("pbResultGrid");

  function setFeedback(text, isError = false) {
    if (!feedbackEl) return;
    feedbackEl.textContent = text;
    feedbackEl.classList.toggle("error", isError);
  }

  function setStage(nextPhase) {
    phase = nextPhase;
    if (espViewEl) espViewEl.classList.toggle("is-focus-mode", phase !== "ready");
    if (readyStageEl) readyStageEl.classList.toggle("active", phase === "ready");
    if (captureStageEl) captureStageEl.classList.toggle("active", phase === "countdown" || phase === "capturing");
    if (resultStageEl) resultStageEl.classList.toggle("active", phase === "result");
    if (previewStageEl) previewStageEl.classList.toggle("active", phase === "preview_wait" || phase === "preview_result");

    if (countdownBoxEl) countdownBoxEl.hidden = phase !== "countdown";
    if (progressBoxEl) progressBoxEl.hidden = phase !== "capturing";
    if (previewWaitBoxEl) previewWaitBoxEl.hidden = phase !== "preview_wait";
    if (previewResultBoxEl) previewResultBoxEl.hidden = phase !== "preview_result";
    if (viewToggleGroupEl) viewToggleGroupEl.hidden = phase !== "result";
    if (resetBtn) {
      resetBtn.hidden = phase !== "result" && phase !== "preview_result";
      const labelSpan = resetBtn.querySelector("span:last-child");
      if (labelSpan) labelSpan.textContent = phase === "preview_result" ? "Preview Ulang" : "Jepret Lagi";
    }
    if (doneBtn) doneBtn.hidden = phase !== "result" && phase !== "preview_result";

    if (phaseBadgeEl) {
      const labelMap = {
        ready: espOnline ? "Siap" : "Offline",
        countdown: "Countdown",
        capturing: "Memotret",
        result: "Selesai",
        preview_wait: "Preview",
        preview_result: "Preview",
      };
      phaseBadgeEl.textContent = labelMap[phase] || "Siaga";
    }
  }

  function renderReadiness() {
    if (readyBoxEl) readyBoxEl.classList.toggle("is-ready", espOnline);
    if (readyIconEl) readyIconEl.textContent = espOnline ? "photo_camera" : "wifi_off";
    if (readyTitleEl) {
      readyTitleEl.textContent = espOnline
        ? "Perangkat siap memotret"
        : "Menunggu koneksi ESP32-CAM";
    }
    if (readyDescEl) {
      readyDescEl.textContent = espOnline
        ? "Klik tombol di bawah atau tekan Spasi. Sistem akan menghitung mundur 3 detik lalu mengambil 3 potret untuk voting."
        : "Pastikan ESP32-CAM sudah menyala dengan sketch terbaru dan terhubung ke jaringan LAN atau Cloudflare Tunnel yang sama.";
    }
    if (triggerBtn && phase === "ready") {
      triggerBtn.disabled = !espOnline;
    }
    if (previewBtn && phase === "ready") {
      previewBtn.disabled = !espOnline;
    }
    if (triggerBtnLabel && phase === "ready") {
      triggerBtnLabel.textContent = "Jepret (3x Potret)";
    }
    if (phase === "ready" && phaseBadgeEl) {
      phaseBadgeEl.textContent = espOnline ? "Siap" : "Offline";
    }
    if (readyIconWrapEl) {
      readyIconWrapEl.setAttribute("aria-hidden", "true");
    }
  }

  function syncViewModeButtons() {
    const isRaw = viewMode === "raw";
    if (viewRawBtn) {
      viewRawBtn.classList.toggle("btn-primary", isRaw);
      viewRawBtn.classList.toggle("btn-outline", !isRaw);
      viewRawBtn.setAttribute("aria-pressed", String(isRaw));
    }
    if (viewBboxBtn) {
      viewBboxBtn.classList.toggle("btn-primary", !isRaw);
      viewBboxBtn.classList.toggle("btn-outline", isRaw);
      viewBboxBtn.setAttribute("aria-pressed", String(!isRaw));
    }
  }

  function renderShotSummary(item) {
    const decision = item.decision || item.status;
    const confPct = `${Math.round(Number(item.confidence || 0) * 100)}%`;
    if (decision === "accept") {
      return `Ukuran ${item.bottle_size || "-"} · ${confPct}`;
    }
    if (decision === "error") {
      return "Error JPEG";
    }
    const reason = formatRejectReason(item.reject_reason);
    return item.reject_reason === "no_bottle_detected"
      ? reason
      : `${reason} · ${confPct}`;
  }

  function renderProgressSlots() {
    if (!progressGridEl) return;
    if (progressCountEl) {
      progressCountEl.textContent = `${capturedScans.length} / ${TOTAL_SHOTS}`;
    }
    if (progressTitleEl) {
      progressTitleEl.textContent = capturedScans.length === 0
        ? "Menunggu ESP32-CAM mengambil potret 1..."
        : `Menerima potret ${capturedScans.length} dari ${TOTAL_SHOTS}...`;
    }

    const slots = [];
    for (let i = 0; i < TOTAL_SHOTS; i++) {
      const scan = capturedScans[i];
      if (scan) {
        const sid = Number(scan.scan_id);
        slots.push(`
          <div class="pb-slot-card">
            <div class="pb-slot-media">
              <img src="/api/history/${sid}/image/raw?t=${Date.now()}" width="320" height="240" alt="Potret ${i + 1} asli" />
            </div>
            <div class="pb-slot-body">
              <div class="pb-slot-top">
                <span class="pb-slot-title">Potret #${i + 1}</span>
                <span class="badge pass">Masuk</span>
              </div>
              <div class="pb-slot-meta">Scan #${sid}</div>
            </div>
          </div>`);
      } else {
        slots.push(`
          <div class="pb-slot-card">
            <div class="pb-slot-media">
              <div class="pb-slot-placeholder">
                <span class="ms-icon" aria-hidden="true">hourglass_top</span>
                <span>Menunggu potret #${i + 1}</span>
              </div>
            </div>
            <div class="pb-slot-body">
              <div class="pb-slot-top">
                <span class="pb-slot-title">Potret #${i + 1}</span>
                <span class="badge badge-ghost">Proses</span>
              </div>
              <div class="pb-slot-meta">-</div>
            </div>
          </div>`);
      }
    }
    progressGridEl.innerHTML = slots.join("");
  }

  function renderResultStage(isTimeout = false) {
    syncViewModeButtons();
    const acceptCount = capturedScans.filter((s) => s.decision === "accept").length;
    const isPass = acceptCount >= MIN_ACCEPT;

    if (verdictBannerEl) {
      verdictBannerEl.className = `pb-verdict-banner ${isPass ? "pass" : (isTimeout && capturedScans.length === 0 ? "wait" : "fail")}`;
    }
    if (verdictIconEl) {
      verdictIconEl.textContent = isPass
        ? "check_circle"
        : (isTimeout && capturedScans.length === 0 ? "warning" : "cancel");
    }
    if (verdictTitleEl) {
      if (isPass) {
        verdictTitleEl.textContent = "LOLOS (BOTOL DITERIMA)";
      } else if (isTimeout && capturedScans.length === 0) {
        verdictTitleEl.textContent = "Waktu habis: belum ada foto masuk";
      } else {
        verdictTitleEl.textContent = "DITOLAK (BUKAN / TIDAK LOLOS)";
      }
    }
    if (verdictSubEl) {
      if (isTimeout && capturedScans.length < TOTAL_SHOTS) {
        verdictSubEl.textContent = `Hanya menerima ${capturedScans.length} dari ${TOTAL_SHOTS} potret sebelum timeout.`;
      } else {
        verdictSubEl.textContent = isPass
          ? `Memenuhi syarat voting (minimal ${MIN_ACCEPT} dari ${TOTAL_SHOTS} ACCEPT).`
          : `Tidak memenuhi syarat voting (minimal ${MIN_ACCEPT} dari ${TOTAL_SHOTS} ACCEPT).`;
      }
    }
    if (verdictScoreEl) {
      verdictScoreEl.textContent = `${acceptCount} / ${TOTAL_SHOTS} ACCEPT`;
    }

    if (!resultGridEl) return;
    const imgKind = viewMode === "bbox" ? "result" : "raw";
    const cards = [];
    for (let i = 0; i < TOTAL_SHOTS; i++) {
      const scan = capturedScans[i];
      if (!scan) {
        cards.push(`
          <div class="pb-slot-card">
            <div class="pb-slot-media">
              <div class="pb-slot-placeholder">
                <span class="ms-icon" aria-hidden="true">hide_image</span>
                <span>Tidak ada potret</span>
              </div>
            </div>
            <div class="pb-slot-body">
              <div class="pb-slot-top">
                <span class="pb-slot-title">Potret #${i + 1}</span>
                <span class="badge badge-ghost">Kosong</span>
              </div>
              <div class="pb-slot-meta">Tidak diterima dari ESP32-CAM</div>
            </div>
          </div>`);
        continue;
      }
      const sid = Number(scan.scan_id);
      const { badgeClass, label } = formatDecisionBadge(scan);
      const summary = escapeHtml(renderShotSummary(scan));
      cards.push(`
        <div class="pb-slot-card">
          <div class="pb-slot-media">
            <img src="/api/history/${sid}/image/${imgKind}" width="320" height="240" alt="Potret ${i + 1} (${imgKind === "bbox" ? "bounding box" : "asli"})" />
          </div>
          <div class="pb-slot-body">
            <div class="pb-slot-top">
              <span class="pb-slot-title">Potret #${i + 1} · <span class="mono">#${sid}</span></span>
              <span class="badge ${badgeClass}">${escapeHtml(label)}</span>
            </div>
            <div class="pb-slot-meta">${summary}</div>
            <button type="button" class="btn btn-outline btn-sm btn-action" data-pb-detail="${sid}">
              <span class="ms-icon ms-icon-sm" aria-hidden="true">visibility</span>
              <span>Detail</span>
            </button>
          </div>
        </div>`);
    }
    resultGridEl.innerHTML = cards.join("");
  }

  function clearCountdown() {
    if (countdownTimer !== null) {
      clearInterval(countdownTimer);
      countdownTimer = null;
    }
  }

  let previewTimeoutTimer = null;

  function clearPreviewTimer() {
    if (previewTimeoutTimer !== null) {
      clearTimeout(previewTimeoutTimer);
      previewTimeoutTimer = null;
    }
  }

  async function startPreview() {
    if (!espOnline) {
      setFeedback("ESP32-CAM belum terhubung.", true);
      return;
    }
    clearCountdown();
    clearPreviewTimer();
    setFeedback("", false);
    setStage("preview_wait");

    try {
      const res = await fetch("/api/esp/trigger?mode=preview", { method: "POST" });
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        throw new Error(err.detail || `HTTP ${res.status}`);
      }
      previewTimeoutTimer = setTimeout(() => {
        if (phase === "preview_wait") {
          resetToReady();
          setFeedback("Waktu habis: belum ada foto preview dari ESP32-CAM.", true);
        }
      }, 20000);
    } catch (err) {
      resetToReady();
      setFeedback(`Gagal mengirim perintah preview: ${err.message}`, true);
    }
  }

  function onPreviewReady() {
    clearPreviewTimer();
    if (!previewImgEl) return;
    const now = new Date();
    const hh = String(now.getHours()).padStart(2, "0");
    const mm = String(now.getMinutes()).padStart(2, "0");
    const ss = String(now.getSeconds()).padStart(2, "0");
    previewImgEl.src = `/api/image/preview?t=${Date.now()}`;
    if (previewMetaEl) {
      previewMetaEl.textContent = `Preview 1x Foto · ${hh}:${mm}:${ss} · tanpa riwayat`;
    }
    setStage("preview_result");
  }

  function resetToReady() {
    clearCountdown();
    clearPreviewTimer();
    capturedScans = [];
    viewMode = "raw";
    setFeedback("", false);
    setStage("ready");
    renderReadiness();
  }

  async function fireTrigger() {
    baselineScanId = latestScanIdSeen;
    capturedScans = [];
    captureStartedAt = Date.now();
    setStage("capturing");
    renderProgressSlots();

    try {
      const res = await fetch("/api/esp/trigger", { method: "POST" });
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        throw new Error(err.detail || `HTTP ${res.status}`);
      }
    } catch (err) {
      resetToReady();
      setFeedback(`Gagal mengirim perintah jepret: ${err.message}`, true);
    }
  }

  function startPhotobooth() {
    if (phase !== "ready" && phase !== "result") return;
    if (!espOnline) {
      setFeedback("ESP32-CAM belum terhubung.", true);
      return;
    }

    clearCountdown();
    let remaining = COUNTDOWN_SEC;
    if (countdownNumEl) countdownNumEl.textContent = String(remaining);
    if (countdownLabelEl) countdownLabelEl.textContent = "Bersiap memotret...";
    setStage("countdown");

    countdownTimer = setInterval(() => {
      remaining -= 1;
      if (remaining > 0) {
        if (countdownNumEl) countdownNumEl.textContent = String(remaining);
      } else {
        clearCountdown();
        fireTrigger();
      }
    }, 1000);
  }

  function renderConnection(esp = {}) {
    const espCard = document.getElementById("espConnCard");
    const espConnText = document.getElementById("espConnText");
    const espNameVal = document.getElementById("espNameVal");
    const espIpVal = document.getElementById("espIpVal");
    const espLastSeen = document.getElementById("espLastSeen");
    const espRssiCard = document.getElementById("espRssiCard");
    const espRssiVal = document.getElementById("espRssiVal");
    const espRssiLabel = document.getElementById("espRssiLabel");

    espOnline = Boolean(esp.established);
    espCard.className = "kpi-cell";
    if (espRssiCard) espRssiCard.className = "kpi-cell";

    if (espOnline) {
      espCard.classList.add("pass");
      espConnText.textContent = "Terhubung";
      espNameVal.textContent = esp.name || "ESP32-CAM";
      espIpVal.textContent = esp.ip || "-";
      espLastSeen.textContent = esp.last_seen_short
        ? `Aktif ${esp.last_seen_short}`
        : "Siap menerima perintah";

      if (typeof esp.rssi === "number") {
        const rssi = esp.rssi;
        let quality = "Lemah";
        let cls = "fail";
        if (rssi >= -60) {
          quality = "Kuat";
          cls = "pass";
        } else if (rssi >= -75) {
          quality = "Sedang";
          cls = "wait";
        }
        if (espRssiCard) espRssiCard.classList.add(cls);
        if (espRssiVal) espRssiVal.textContent = `${rssi} dBm`;
        if (espRssiLabel) espRssiLabel.textContent = quality;
      } else {
        if (espRssiVal) espRssiVal.textContent = "-";
        if (espRssiLabel) espRssiLabel.textContent = "Belum dilaporkan";
      }
    } else {
      espCard.classList.add("wait");
      espConnText.textContent = "Offline";
      espNameVal.textContent = "-";
      espIpVal.textContent = "-";
      espLastSeen.textContent = "Menunggu koneksi";
      if (espRssiVal) espRssiVal.textContent = "-";
      if (espRssiLabel) espRssiLabel.textContent = "-";
    }

    renderReadiness();
  }

  function render(data) {
    latestScanIdSeen = Number(data.scan_id || 0);
    renderConnection(data.esp);

    if (phase === "capturing") {
      const history = Array.isArray(data.history) ? data.history : [];
      const newEspScans = history
        .filter((item) => item.source === "ESP32-CAM" && Number(item.scan_id) > baselineScanId)
        .sort((a, b) => Number(a.scan_id) - Number(b.scan_id))
        .slice(0, TOTAL_SHOTS);

      if (newEspScans.length !== capturedScans.length) {
        capturedScans = newEspScans;
        renderProgressSlots();
      }

      if (capturedScans.length >= TOTAL_SHOTS) {
        setStage("result");
        renderResultStage(false);
        return;
      }

      if (Date.now() - captureStartedAt >= CAPTURE_TIMEOUT_MS) {
        setStage("result");
        renderResultStage(true);
      }
    }
  }

  if (triggerBtn) triggerBtn.addEventListener("click", startPhotobooth);
  if (previewBtn) previewBtn.addEventListener("click", startPreview);
  if (resetBtn) {
    resetBtn.addEventListener("click", () => {
      if (phase === "preview_result") {
        startPreview();
      } else {
        startPhotobooth();
      }
    });
  }
  if (doneBtn) doneBtn.addEventListener("click", resetToReady);
  if (viewRawBtn) {
    viewRawBtn.addEventListener("click", () => {
      viewMode = "raw";
      renderResultStage(false);
    });
  }
  if (viewBboxBtn) {
    viewBboxBtn.addEventListener("click", () => {
      viewMode = "bbox";
      renderResultStage(false);
    });
  }
  if (resultGridEl) {
    resultGridEl.addEventListener("click", (e) => {
      const btn = e.target.closest("button[data-pb-detail]");
      if (!btn) return;
      const sid = Number(btn.dataset.pbDetail);
      if (!Number.isNaN(sid) && onOpenSnapshot) {
        onOpenSnapshot(sid, btn);
      }
    });
  }

  document.addEventListener("keydown", (e) => {
    const espView = document.getElementById("viewEsp");
    if (!espView || !espView.classList.contains("active")) return;
    const modalOpen = !document.getElementById("snapshotModal")?.hidden || !document.getElementById("queueTagModal")?.hidden;
    if (modalOpen) return;
    if (e.key === "Escape" && (phase === "result" || phase === "preview_result" || phase === "preview_wait")) {
      resetToReady();
      return;
    }
    if (e.code !== "Space") return;
    const tag = (e.target && e.target.tagName) ? e.target.tagName.toLowerCase() : "";
    if (tag === "input" || tag === "textarea" || tag === "select" || tag === "button") return;
    if (espOnline && (phase === "ready" || phase === "result")) {
      e.preventDefault();
      startPhotobooth();
    }
  });

  setStage("ready");
  renderReadiness();

  return { render, onPreviewReady };
}
