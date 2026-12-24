export function initSettingsModule({ onSettingsChanged } = {}) {
  const formEl = document.getElementById("settingsForm");
  const saveBtn = document.getElementById("settingsSaveBtn");
  const resetBtn = document.getElementById("settingsResetBtn");
  const feedbackEl = document.getElementById("settingsFeedback");

  const acceptInput = document.getElementById("settingAcceptMin");
  const capInput = document.getElementById("settingCapMin");
  const greenInput = document.getElementById("settingGreenMin");
  const sizeInput = document.getElementById("settingSizeMin");
  const camDistInput = document.getElementById("settingCamDistance");
  const camFovInput = document.getElementById("settingCamFov");
  const radiusSInput = document.getElementById("settingRadiusS");
  const radiusMInput = document.getElementById("settingRadiusM");
  const radiusLInput = document.getElementById("settingRadiusL");
  const radiusXLInput = document.getElementById("settingRadiusXL");
  const guideBtn = document.getElementById("dimGuideBtn");
  const guideModalEl = document.getElementById("dimGuideModal");
  const guideCloseBtn = document.getElementById("dimGuideCloseBtn");

  const acceptVal = document.getElementById("settingAcceptMinVal");
  const capVal = document.getElementById("settingCapMinVal");
  const greenVal = document.getElementById("settingGreenMinVal");
  const sizeVal = document.getElementById("settingSizeMinVal");

  const sysEnvEl = document.getElementById("sysEnvBadge");
  const sysModelEl = document.getElementById("sysModelVal");
  const sysClassesEl = document.getElementById("sysClassesVal");
  const sysApiKeyEl = document.getElementById("sysApiKeyBadge");
  const sysTunnelEl = document.getElementById("sysTunnelBadge");
  const sysTunnelUrlEl = document.getElementById("sysTunnelUrlVal");
  const sysSnapshotEl = document.getElementById("sysSnapshotVal");

  let currentRaw = 0.10;

  function setFeedback(text, isError = false) {
    if (!feedbackEl) return;
    feedbackEl.textContent = text;
    feedbackEl.classList.toggle("error", isError);
  }

  function updateSliderLabels() {
    if (acceptVal && acceptInput) acceptVal.textContent = `${acceptInput.value}%`;
    if (capVal && capInput) capVal.textContent = `${capInput.value}%`;
    if (greenVal && greenInput) greenVal.textContent = `${greenInput.value}%`;
    if (sizeVal && sizeInput) sizeVal.textContent = `${sizeInput.value}%`;
  }

  function applySettingsData(data) {
    const s = data.settings || {};
    currentRaw = Number(s.conf_raw ?? 0.10);
    if (acceptInput) acceptInput.value = String(Math.round(Number(s.conf_accept_min ?? 0.85) * 100));
    if (capInput) capInput.value = String(Math.round(Number(s.conf_cap_min ?? 0.25) * 100));
    if (greenInput) greenInput.value = String(Math.round(Number(s.conf_green_min ?? 0.25) * 100));
    if (sizeInput) sizeInput.value = String(Math.round(Number(s.conf_size_min ?? 0.30) * 100));
    if (camDistInput) camDistInput.value = String(Number(s.cam_distance_cm ?? 0));
    if (camFovInput) camFovInput.value = String(Number(s.cam_fov_deg ?? 56));
    if (radiusSInput) radiusSInput.value = String(Number(s.radius_s_cm ?? 2.9));
    if (radiusMInput) radiusMInput.value = String(Number(s.radius_m_cm ?? 3.3));
    if (radiusLInput) radiusLInput.value = String(Number(s.radius_l_cm ?? 3.7));
    if (radiusXLInput) radiusXLInput.value = String(Number(s.radius_xl_cm ?? 4.4));
    updateSliderLabels();

    const sys = data.system || {};
    if (sysEnvEl) {
      const env = String(sys.env || "prod").toLowerCase();
      sysEnvEl.textContent = env.toUpperCase();
      sysEnvEl.className = `badge ${env === "prod" ? "pass" : "wait"}`;
    }
    if (sysModelEl) sysModelEl.textContent = sys.model || "best.pt";
    if (sysClassesEl) {
      sysClassesEl.textContent = Array.isArray(sys.classes) ? sys.classes.join(", ") : "-";
    }
    if (sysApiKeyEl) {
      const active = Boolean(sys.api_key_active);
      sysApiKeyEl.textContent = active ? "Aktif" : "Nonaktif";
      sysApiKeyEl.className = `badge ${active ? "pass" : "badge-ghost"}`;
    }
    if (sysTunnelEl) {
      const ok = Boolean(sys.cftunnel_configured);
      sysTunnelEl.textContent = ok ? "Terkonfigurasi" : "Kosong";
      sysTunnelEl.className = `badge ${ok ? "pass" : "wait"}`;
    }
    if (sysTunnelUrlEl) {
      sysTunnelUrlEl.textContent = sys.cftunnel_base_url || "-";
    }
    if (sysSnapshotEl) {
      const cnt = Number(sys.snapshot_count ?? 0);
      const mb = Number(sys.snapshot_size_mb ?? 0);
      sysSnapshotEl.textContent = `${cnt} file · ${mb.toFixed(2)} MB`;
    }
  }

  async function fetchSettings() {
    try {
      const res = await fetch("/api/settings", { cache: "no-store" });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      applySettingsData(data);
    } catch (err) {
      setFeedback(`Gagal memuat pengaturan: ${err.message}`, true);
    }
  }

  async function saveSettings(e) {
    e.preventDefault();
    if (saveBtn) {
      saveBtn.disabled = true;
      saveBtn.textContent = "Menyimpan...";
    }
    setFeedback("");
    try {
      const payload = {
        conf_raw: currentRaw,
        conf_accept_min: Number(acceptInput.value) / 100,
        conf_cap_min: Number(capInput.value) / 100,
        conf_green_min: Number(greenInput.value) / 100,
        conf_size_min: Number(sizeInput.value) / 100,
        cam_distance_cm: Math.max(0, Number(camDistInput ? camDistInput.value : 0) || 0),
        cam_fov_deg: Math.min(120, Math.max(20, Number(camFovInput ? camFovInput.value : 56) || 56)),
        radius_s_cm: Math.min(20, Math.max(0, Number(radiusSInput ? radiusSInput.value : 2.9) || 0)),
        radius_m_cm: Math.min(20, Math.max(0, Number(radiusMInput ? radiusMInput.value : 3.3) || 0)),
        radius_l_cm: Math.min(20, Math.max(0, Number(radiusLInput ? radiusLInput.value : 3.7) || 0)),
        radius_xl_cm: Math.min(20, Math.max(0, Number(radiusXLInput ? radiusXLInput.value : 4.4) || 0)),
      };
      const res = await fetch("/api/settings", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
      applySettingsData(data);
      setFeedback("Threshold disimpan & langsung aktif.");
      if (onSettingsChanged) onSettingsChanged();
    } catch (err) {
      setFeedback(`Gagal menyimpan: ${err.message}`, true);
    } finally {
      if (saveBtn) {
        saveBtn.disabled = false;
        saveBtn.textContent = "Simpan Threshold";
      }
    }
  }

  async function resetSettings() {
    if (resetBtn) resetBtn.disabled = true;
    setFeedback("");
    try {
      const res = await fetch("/api/settings/reset", { method: "POST" });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
      applySettingsData(data);
      setFeedback("Threshold dikembalikan ke default.");
      if (onSettingsChanged) onSettingsChanged();
    } catch (err) {
      setFeedback(`Gagal mereset: ${err.message}`, true);
    } finally {
      if (resetBtn) resetBtn.disabled = false;
    }
  }

  function openGuideModal() {
    if (!guideModalEl) return;
    guideModalEl.hidden = false;
    guideModalEl.classList.add("open");
    if (guideCloseBtn) guideCloseBtn.focus();
  }

  function closeGuideModal() {
    if (!guideModalEl) return;
    guideModalEl.classList.remove("open");
    guideModalEl.hidden = true;
    if (guideBtn) guideBtn.focus();
  }

  if (guideBtn) guideBtn.addEventListener("click", openGuideModal);
  if (guideCloseBtn) guideCloseBtn.addEventListener("click", closeGuideModal);
  if (guideModalEl) {
    guideModalEl.addEventListener("click", (e) => {
      if (e.target === guideModalEl) closeGuideModal();
    });
  }
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && guideModalEl && !guideModalEl.hidden) {
      closeGuideModal();
    }
  });

  [acceptInput, capInput, greenInput, sizeInput].forEach((el) => {
    if (el) el.addEventListener("input", updateSliderLabels);
  });
  if (formEl) formEl.addEventListener("submit", saveSettings);
  if (resetBtn) resetBtn.addEventListener("click", resetSettings);

  return { fetchSettings };
}
