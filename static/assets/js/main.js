<<<<<<< HEAD
import { initEspTelemetryModule } from "./modules/esp-telemetry.js?v=20261226c";
import { initTrainingPhotoboothModule } from "./modules/training-photobooth.js?v=20261226c";
import { initManualCheck } from "./modules/manual-check.js?v=20261225c";
import { initNetworkModule } from "./modules/network.js?v=20261224y";
import { initHistoryModule } from "./modules/history.js?v=20261228a";
import { initQueueModule } from "./modules/queue.js?v=20261228a";
import { initSettingsModule } from "./modules/settings.js?v=20261226b";
=======
import { initEspTelemetryModule } from "./modules/esp-telemetry.js?v=20261229b";
import { initManualCheck } from "./modules/manual-check.js?v=20261229b";
import { initNetworkModule } from "./modules/network.js?v=20261229b";
import { initHistoryModule } from "./modules/history.js?v=20261230a";
import { initQueueModule } from "./modules/queue.js?v=20261229b";
import { initSettingsModule } from "./modules/settings.js?v=20261229b";
>>>>>>> 3bfdc99 (Update v1)

const MENU_CONFIG = {
  esp: { navId: "navEsp", viewId: "viewEsp", title: "Live ESP Cam" },
  training: { navId: "navTraining", viewId: "viewTraining", title: "Training Photobooth" },
  manual: { navId: "navManual", viewId: "viewManual", title: "Manual Check" },
  history: { navId: "navHistory", viewId: "viewHistory", title: "Riwayat Scan" },
  queue: { navId: "navQueue", viewId: "viewQueue", title: "Antrean Anotasi" },
  network: { navId: "navNetwork", viewId: "viewNetwork", title: "IP Laptop" },
  settings: { navId: "navSettings", viewId: "viewSettings", title: "Pengaturan ESP" },
};

const appState = {
  hasLoadedOnce: false,
};

const sidebarNavEl = document.getElementById("sidebarNav");
const sidebarToggleBtn = document.getElementById("sidebarToggleBtn");
const mobileMenuBtn = document.getElementById("mobileMenuBtn");
const themeToggleBtn = document.getElementById("themeToggleBtn");
const mobileThemeToggleBtn = document.getElementById("mobileThemeToggleBtn");
const offlineBannerEl = document.getElementById("offlineBanner");
const headerSyncPillEl = document.getElementById("headerSyncPill");
const headerSyncLabelEl = document.getElementById("headerSyncLabel");
const headerSyncTimeEl = document.getElementById("headerSyncTime");

const MONTH_SHORT_ID = [
  "Jan", "Feb", "Mar", "Apr", "Mei", "Jun",
  "Jul", "Agu", "Sep", "Okt", "Nov", "Des",
];

function formatHeaderTimestamp(timestamp) {
  const match = String(timestamp || "").match(/^(\d{4})-(\d{2})-(\d{2})\s+(\d{2}:\d{2}:\d{2})/);
  if (match) {
    const day = Number(match[3]);
    const month = MONTH_SHORT_ID[Number(match[2]) - 1] || match[2];
    return `${day} ${month}, ${match[4]}`;
  }
  return timestamp || "";
}

function setHeaderSync(label, timeText, isOffline = false) {
  if (headerSyncPillEl) {
    headerSyncPillEl.classList.toggle("is-offline", isOffline);
  }
  if (headerSyncLabelEl) {
    headerSyncLabelEl.textContent = label;
    headerSyncLabelEl.hidden = !label;
  }
  if (headerSyncTimeEl) {
    headerSyncTimeEl.textContent = timeText;
  }
}

function applyThemeUi(theme) {
  const isDark = theme === "dark";
  document.documentElement.setAttribute("data-theme", theme);

  themeToggleBtn.setAttribute("aria-pressed", String(isDark));
  mobileThemeToggleBtn.setAttribute("aria-pressed", String(isDark));

  document.getElementById("themeToggleLabel").textContent = isDark ? "Mode Terang" : "Mode Gelap";
  document.getElementById("themeStateBadge").textContent = isDark ? "Dark" : "Light";
  document.getElementById("mobileThemeLabel").textContent = isDark ? "Terang" : "Gelap";
  const themeToggleIconEl = document.getElementById("themeToggleIcon");
  if (themeToggleIconEl) {
    themeToggleIconEl.textContent = isDark ? "light_mode" : "dark_mode";
  }
}

function toggleTheme() {
  const current = document.documentElement.getAttribute("data-theme") === "dark" ? "dark" : "light";
  const next = current === "dark" ? "light" : "dark";
  try {
    localStorage.setItem("lorenk_theme", next);
  } catch (_e) {}
  applyThemeUi(next);
}

function applySidebarCollapseUi(collapsed) {
  document.documentElement.setAttribute("data-sidebar", collapsed ? "collapsed" : "expanded");
  if (sidebarToggleBtn) {
    sidebarToggleBtn.setAttribute("aria-expanded", String(!collapsed));
    sidebarToggleBtn.setAttribute("aria-label", collapsed ? "Perluas sidebar" : "Perkecil sidebar");
    sidebarToggleBtn.setAttribute("title", collapsed ? "Perluas sidebar" : "Perkecil sidebar");
  }
}

function toggleSidebarCollapse() {
  const current = document.documentElement.getAttribute("data-sidebar") === "collapsed";
  const next = !current;
  try {
    localStorage.setItem("lorenk_sidebar_collapsed", String(next));
  } catch (_e) {}
  applySidebarCollapseUi(next);
}

function setMobileNavOpen(open) {
  sidebarNavEl.classList.toggle("open", open);
  mobileMenuBtn.setAttribute("aria-expanded", String(open));
  mobileMenuBtn.textContent = open ? "Tutup" : "Menu";
}

const networkModule = initNetworkModule();
const settingsModule = initSettingsModule({
  onSettingsChanged: fetchStatus,
});
let queueModule = null;
let manualCheckModule = null;
const historyModule = initHistoryModule({
  onRefreshRequested: fetchStatus,
  onAddToQueue: (scanId) => queueModule && queueModule.addToQueue(scanId),
  onRemoveFromQueue: (scanId) => queueModule && queueModule.removeFromQueue(scanId),
});
queueModule = initQueueModule({
  onOpenSnapshot: (scanId, triggerEl) => historyModule.openSnapshotModal(scanId, triggerEl),
  onQueueChanged: fetchStatus,
  onQueueSynced: (items) => {
    historyModule.syncQueueStatus(items);
    if (manualCheckModule) manualCheckModule.syncQueueStatus(items);
  },
});
const espTelemetryModule = initEspTelemetryModule({
  onOpenSnapshot: (scanId, triggerEl) => historyModule.openSnapshotModal(scanId, triggerEl),
});
const trainingPhotoboothModule = initTrainingPhotoboothModule({
  onQueueChanged: fetchStatus,
});

manualCheckModule = initManualCheck({
  onUploadSuccess: fetchStatus,
  onAddToQueue: (scanId) => queueModule && queueModule.addToQueue(scanId),
  onRemoveFromQueue: (scanId) => queueModule && queueModule.removeFromQueue(scanId),
});

function renderStatus(data) {
  appState.hasLoadedOnce = true;

  if (data.last_updated) {
    setHeaderSync("Update terakhir", formatHeaderTimestamp(data.last_updated), false);
  } else {
    setHeaderSync("Status", "Siap menerima foto", false);
  }

  espTelemetryModule.render(data);
  trainingPhotoboothModule.render(data);
  historyModule.updatePanel(data);
  queueModule.updateBadgeFromStatus(data.queue_pending_count);
}

async function fetchStatus() {
  let data;
  try {
    const res = await fetch("/api/status", { cache: "no-store" });
    if (!res.ok) {
      offlineBannerEl.classList.add("visible");
      setHeaderSync("Status", "Server offline", true);
      historyModule.renderError(appState.hasLoadedOnce);
      return;
    }
    data = await res.json();
  } catch (_err) {
    offlineBannerEl.classList.add("visible");
    setHeaderSync("Status", "Server offline", true);
    historyModule.renderError(appState.hasLoadedOnce);
    return;
  }

  offlineBannerEl.classList.remove("visible");
  try {
    renderStatus(data);
  } catch (err) {
    console.error("Gagal merender status dashboard:", err);
  }
}

function switchMenu(menu) {
  const target = MENU_CONFIG[menu] ? menu : "esp";

  Object.entries(MENU_CONFIG).forEach(([key, cfg]) => {
    const isCurrent = key === target;
    const navEl = document.getElementById(cfg.navId);
    const viewEl = document.getElementById(cfg.viewId);

    navEl.classList.toggle("active", isCurrent);
    navEl.setAttribute("aria-current", isCurrent ? "page" : "false");
    viewEl.classList.toggle("active", isCurrent);
  });

  document.getElementById("pageTitle").textContent = MENU_CONFIG[target].title;
  setMobileNavOpen(false);

  if (target === "network") {
    networkModule.fetchNetworkInfo();
  } else if (target === "queue") {
    queueModule.fetchQueue();
  } else if (target === "settings") {
    settingsModule.fetchSettings();
  }
}

if (sidebarToggleBtn) {
  sidebarToggleBtn.addEventListener("click", toggleSidebarCollapse);
}

themeToggleBtn.addEventListener("click", toggleTheme);
mobileThemeToggleBtn.addEventListener("click", toggleTheme);
mobileMenuBtn.addEventListener("click", () => {
  setMobileNavOpen(!sidebarNavEl.classList.contains("open"));
});

document.querySelectorAll("[data-menu]").forEach((btn) => {
  btn.addEventListener("click", () => {
    switchMenu(btn.dataset.menu);
  });
});

document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") {
    if (historyModule.closeRescanModal()) {
      return;
    }
    historyModule.closeSnapshotModal();
    queueModule.closeTagModal();
    if (sidebarNavEl.classList.contains("open")) {
      setMobileNavOpen(false);
      mobileMenuBtn.focus();
    }
  }
});

applyThemeUi(document.documentElement.getAttribute("data-theme") || "light");
applySidebarCollapseUi(document.documentElement.getAttribute("data-sidebar") === "collapsed");
fetchStatus();
queueModule.fetchQueue();
networkModule.fetchNetworkInfo();

let sseRefreshTimer = null;
function scheduleStatusRefresh() {
  if (sseRefreshTimer !== null) return;
  sseRefreshTimer = setTimeout(() => {
    sseRefreshTimer = null;
    fetchStatus();
  }, 80);
}

function connectEvents() {
  if (typeof window.EventSource !== "function") {
    setInterval(fetchStatus, 5000);
    return;
  }
  const source = new EventSource("/api/events");
  source.addEventListener("message", (event) => {
    try {
      const msg = JSON.parse(event.data || "{}");
      if (msg.type === "connected" || msg.type === "status") {
        scheduleStatusRefresh();
      } else if (msg.type === "preview") {
        if (trainingPhotoboothModule.isWaitingOrActive()) {
          trainingPhotoboothModule.onPreviewReady();
        } else {
          espTelemetryModule.onPreviewReady();
        }
      } else if (msg.type === "queue") {
        scheduleStatusRefresh();
        queueModule.fetchQueue();
      }
    } catch (_err) {
      scheduleStatusRefresh();
    }
  });
  source.addEventListener("error", () => {
    // EventSource otomatis reconnect; cukup tandai jika server benar-benar offline
    if (source.readyState === EventSource.CLOSED) {
      setHeaderSync("Status", "Koneksi terputus", true);
    }
  });
}

connectEvents();