import { copyTextToClipboard, escapeHtml } from "../core/utils.js?v=20261223b";

export function initNetworkModule() {
  let networkData = null;
  let selectedNetworkIp = null;

  const refreshBtn = document.getElementById("networkRefreshBtn");
  const copyUrlBtn = document.getElementById("networkCopyUrlBtn");
  const copySnippetBtn = document.getElementById("networkCopySnippetBtn");
  const copyFeedbackEl = document.getElementById("networkCopyFeedback");
  const statusBannerEl = document.getElementById("networkStatusBanner");
  const browserHostNoteEl = document.getElementById("networkBrowserHostNote");
  const tableBodyEl = document.getElementById("networkTableBody");

  function setNetworkBanner(text, variant = "") {
    statusBannerEl.className = "network-banner";
    if (!text) {
      statusBannerEl.textContent = "";
      return;
    }
    if (variant) {
      statusBannerEl.classList.add(variant);
    }
    statusBannerEl.classList.add("visible");
    statusBannerEl.textContent = text;
  }

  function setCopyFeedback(text, isError = false) {
    copyFeedbackEl.textContent = text;
    copyFeedbackEl.classList.toggle("error", isError);
  }

  async function handleCopyText(text, successLabel) {
    if (!text) return;
    try {
      await copyTextToClipboard(text);
      setCopyFeedback(successLabel, false);
    } catch (_err) {
      setCopyFeedback("Gagal menyalin otomatis. Salin manual dari kotak teks.", true);
    }
  }

  function getActiveEntry() {
    if (!networkData || !Array.isArray(networkData.addresses) || networkData.addresses.length === 0) {
      return null;
    }
    const found = networkData.addresses.find((item) => item.ip === selectedNetworkIp);
    if (found) return found;
    const primary = networkData.addresses.find((item) => item.is_primary);
    return primary || networkData.addresses[0];
  }

  function render() {
    if (!networkData) return;

    const hostLabel = networkData.hostname || "-";
    document.getElementById("networkHostPort").textContent = `Port ${networkData.port} | ${hostLabel}`;

    if (networkData.browser_host === "localhost" || networkData.browser_host === "127.0.0.1") {
      browserHostNoteEl.textContent = `Dashboard dibuka lewat ${networkData.browser_host}. ESP32-CAM tidak bisa mengakses ${networkData.browser_host} dan harus memakai IPv4 LAN laptop di bawah.`;
      browserHostNoteEl.className = "network-banner visible";
    } else {
      browserHostNoteEl.textContent = "";
      browserHostNoteEl.className = "network-banner";
    }

    const addresses = Array.isArray(networkData.addresses) ? networkData.addresses : [];
    const activeEntry = getActiveEntry();

    if (!activeEntry) {
      selectedNetworkIp = null;
      document.getElementById("networkPrimaryIp").textContent = "-";
      document.getElementById("networkUploadUrl").textContent = "-";
      document.getElementById("networkSnippetBox").textContent =
        "// Tidak ada IPv4 LAN yang terdeteksi.\n// Hubungkan laptop ke Wi-Fi/hotspot lalu klik Deteksi Ulang IP.";
      copyUrlBtn.disabled = true;
      copySnippetBtn.disabled = true;
      setNetworkBanner(
        "Tidak ada alamat IPv4 LAN yang terdeteksi. Hubungkan laptop ke hotspot/Wi-Fi yang sama dengan ESP32-CAM, lalu klik Deteksi Ulang IP.",
        "warn"
      );
      tableBodyEl.innerHTML = `
        <tr>
          <td colspan="4" class="table-state-cell">
            Belum ada IPv4 non-loopback yang aktif. Sambungkan Wi-Fi atau hotspot terlebih dahulu.
          </td>
        </tr>`;
      return;
    }

    selectedNetworkIp = activeEntry.ip;
    const snippet = `String serverName = "${activeEntry.upload_url}";`;

    document.getElementById("networkPrimaryIp").textContent = activeEntry.ip;
    document.getElementById("networkUploadUrl").textContent = activeEntry.upload_url;
    document.getElementById("networkSnippetBox").textContent = snippet;
    copyUrlBtn.disabled = false;
    copySnippetBtn.disabled = false;

    if (activeEntry.scope === "Link-Local") {
      setNetworkBanner(
        "IP yang terpilih bertipe Link-Local (169.254.x.x). Pastikan laptop sudah mendapat IP dari router atau hotspot.",
        "warn"
      );
    } else {
      setNetworkBanner("");
    }

    tableBodyEl.innerHTML = addresses.map((item) => {
      const isSelected = item.ip === activeEntry.ip;
      const scopeBadgeClass = item.scope === "Link-Local" ? "wait" : "info";
      const badges = [];
      if (item.is_primary) {
        badges.push('<span class="badge pass">Utama</span>');
      }
      if (isSelected) {
        badges.push('<span class="badge info">Dipilih</span>');
      }
      return `
        <tr>
          <td class="mono">${escapeHtml(item.ip)} ${badges.join(" ")}</td>
          <td><span class="badge ${scopeBadgeClass}">${escapeHtml(item.scope)}</span></td>
          <td class="mono">${escapeHtml(item.upload_url)}</td>
          <td>
            <div class="row-actions">
              <button type="button" class="btn btn-outline btn-xs" data-net-action="select" data-ip="${escapeHtml(item.ip)}" ${isSelected ? "disabled" : ""}>
                ${isSelected ? "Dipilih" : "Gunakan IP"}
              </button>
              <button type="button" class="btn btn-outline btn-xs" data-net-action="copy" data-url="${escapeHtml(item.upload_url)}">
                Salin URL
              </button>
            </div>
          </td>
        </tr>`;
    }).join("");
  }

  async function fetchNetworkInfo() {
    refreshBtn.disabled = true;
    refreshBtn.textContent = "Mendeteksi...";
    setCopyFeedback("");
    setNetworkBanner("Mendeteksi alamat IP laptop...", "");

    try {
      const res = await fetch("/api/network", { cache: "no-store" });
      if (!res.ok) {
        throw new Error(`HTTP ${res.status}`);
      }
      networkData = await res.json();
      render();
    } catch (_err) {
      networkData = null;
      document.getElementById("networkPrimaryIp").textContent = "-";
      document.getElementById("networkUploadUrl").textContent = "-";
      document.getElementById("networkHostPort").textContent = "-";
      document.getElementById("networkSnippetBox").textContent =
        "// Gagal memuat informasi jaringan dari server.";
      copyUrlBtn.disabled = true;
      copySnippetBtn.disabled = true;
      setNetworkBanner(
        "Gagal mendeteksi IP dari server. Pastikan uvicorn berjalan, lalu klik Deteksi Ulang IP.",
        "error"
      );
      tableBodyEl.innerHTML = `
        <tr>
          <td colspan="4" class="table-state-cell error">
            Gagal memuat daftar IP laptop karena server tidak merespons.
          </td>
        </tr>`;
    } finally {
      refreshBtn.disabled = false;
      refreshBtn.textContent = "Deteksi Ulang IP";
    }
  }

  refreshBtn.addEventListener("click", fetchNetworkInfo);

  copyUrlBtn.addEventListener("click", () => {
    const activeEntry = getActiveEntry();
    if (activeEntry) {
      handleCopyText(activeEntry.upload_url, "URL upload tersalin");
    }
  });

  copySnippetBtn.addEventListener("click", () => {
    const activeEntry = getActiveEntry();
    if (activeEntry) {
      handleCopyText(`String serverName = "${activeEntry.upload_url}";`, "Baris serverName tersalin");
    }
  });

  tableBodyEl.addEventListener("click", (e) => {
    const btn = e.target.closest("button[data-net-action]");
    if (!btn || btn.disabled) return;

    const action = btn.dataset.netAction;
    if (action === "select" && btn.dataset.ip) {
      selectedNetworkIp = btn.dataset.ip;
      setCopyFeedback("");
      render();
    } else if (action === "copy" && btn.dataset.url) {
      handleCopyText(btn.dataset.url, "URL tersalin");
    }
  });

  return { fetchNetworkInfo };
}
