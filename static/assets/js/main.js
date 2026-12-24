import { initEspTelemetryModule } from "./modules/esp-telemetry.js?v=20261224c";
import { initManualCheck } from "./modules/manual-check.js?v=20261224b";
import { initNetworkModule } from "./modules/network.js?v=20261224b";
import { initHistoryModule } from "./modules/history.js?v=20261224b";
import { initQueueModule } from "./modules/queue.js?v=20261224h";

const MENU_CONFIG = {
  esp: { navId: "navEsp", viewId: "viewEsp", title: "ESP Telemetry" },
  manual: { navId: "navManual", viewId: "viewManual", title: "Manual Check" },
  history: { navId: "navHistory", viewId: "viewHistory", title: "Riwayat Scan" },
  queue: { navId: "navQueue", viewId: "viewQueue", title: "Antrean Anotasi" },
  network: { navId: "navNetwork", viewId: "viewNetwork", title: "IP Laptop" },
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
const headerSyncTimeEl = document.getElementById("headerSyncTime");

function applyThemeUi(theme) {
  const isDark = theme === "dark";
  document.documentElement.setAttribute("data-theme", theme);

  themeToggleBtn.setAttribute("aria-pressed", String(isDark));
  mobileThemeToggleBtn.setAttribute("aria-pressed", String(isDark));

  document.getElementById("themeToggleLabel").textContent = isDark ? "Mode Terang" : "Mode Gelap";
  document.getElementById("themeStateBadge").textContent = isDark ? "Dark" : "Light";
  document.getElementById("mobileThemeLabel").textContent = isDark ? "Terang" : "Gelap";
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
let queueModule = null;
const historyModule = initHistoryModule({
  onRefreshRequested: fetchStatus,
  onAddToQueue: (scanId) => queueModule && queueModule.addToQueue(scanId),
  onRemoveFromQueue: (scanId) => queueModule && queueModule.removeFromQueue(scanId),
});
queueModule = initQueueModule({
  onOpenSnapshot: (scanId, triggerEl) => historyModule.openSnapshotModal(scanId, triggerEl),
  onQueueChanged: fetchStatus,
  onQueueSynced: (scanIds) => historyModule.syncQueuedIds(scanIds),
});
const espTelemetryModule = initEspTelemetryModule();

initManualCheck({
  onUploadSuccess: fetchStatus,
});

function renderStatus(data) {
  appState.hasLoadedOnce = true;

  headerSyncTimeEl.textContent = data.last_updated
    ? `Update: ${data.last_updated}`
    : "Terhubung: siap menerima foto";

  espTelemetryModule.render(data);
  historyModule.updatePanel(data);
  queueModule.updateBadgeFromStatus(data.queue_pending_count);
}

async function fetchStatus() {
  let data;
  try {
    const res = await fetch("/api/status", { cache: "no-store" });
    if (!res.ok) {
      offlineBannerEl.classList.add("visible");
      headerSyncTimeEl.textContent = "Server offline";
      historyModule.renderError(appState.hasLoadedOnce);
      return;
    }
    data = await res.json();
  } catch (_err) {
    offlineBannerEl.classList.add("visible");
    headerSyncTimeEl.textContent = "Server offline";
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
setInterval(fetchStatus, 1500);
