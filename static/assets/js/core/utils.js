export function escapeHtml(value) {
  return String(value)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/\"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

export async function copyTextToClipboard(text) {
  if (!text) return false;
  if (navigator.clipboard && window.isSecureContext) {
    await navigator.clipboard.writeText(text);
    return true;
  }
  const textarea = document.createElement("textarea");
  textarea.value = text;
  textarea.setAttribute("readonly", "");
  textarea.style.position = "fixed";
  textarea.style.left = "-9999px";
  document.body.appendChild(textarea);
  textarea.select();
  const ok = document.execCommand("copy");
  document.body.removeChild(textarea);
  if (!ok) {
    throw new Error("copy failed");
  }
  return true;
}

export function showImageElement(img, emptyEl, viewportEl, srcUrl) {
  img.src = srcUrl;
  img.classList.remove("is-hidden");
  if (emptyEl) emptyEl.classList.add("is-hidden");
  if (viewportEl) viewportEl.classList.add("has-media");
}

export function hideImageElement(img, emptyEl, viewportEl) {
  img.classList.add("is-hidden");
  if (emptyEl) emptyEl.classList.remove("is-hidden");
  if (viewportEl) viewportEl.classList.remove("has-media");
}

export function bindImageFallback(imgId, emptyId, viewportId) {
  const img = document.getElementById(imgId);
  const emptyEl = document.getElementById(emptyId);
  const viewportEl = document.getElementById(viewportId);
  if (!img) return;
  img.addEventListener("error", () => {
    hideImageElement(img, emptyEl, viewportEl);
  });
}

const REJECT_REASON_MAP = {
  no_bottle_detected: "Tidak ada botol",
  multiple_bottles_detected: "Lebih dari 1 botol",
  cap_detected: "Tutup terdeteksi",
  green_bottle_detected: "Botol hijau terdeteksi",
<<<<<<< HEAD
  low_confidence_uncertain: "Confidence di bawah ambang",
=======
  low_confidence_uncertain: "Confidence < 80%",
>>>>>>> 3bfdc99 (Update v1)
  invalid_jpeg: "Error JPEG",
  legacy_failed: "Ditolak (scan lama)",
};

export function formatRejectReason(reason) {
  if (!reason) return "-";
  return REJECT_REASON_MAP[reason] || reason;
}

export function formatEngineShort(detectionType) {
  if (detectionType === "best.pt" || detectionType === "primary_engine") return "best.pt";
  if (!detectionType || detectionType === "none") return "-";
  return String(detectionType);
}

export function formatDecisionBadge(item) {
  const decision = item.decision || item.status;
  if (decision === "accept") {
    return { badgeClass: "pass", label: "Accept" };
  }
  if (decision === "error") {
    return { badgeClass: "wait", label: "Error JPEG" };
  }
  return { badgeClass: "fail", label: "Reject" };
}

export function formatVerdictSummary(payload) {
  const decision = payload.decision || payload.status;
  if (decision === "accept") {
    const sizeText = payload.bottle_size ? `Ukuran ${payload.bottle_size}` : "Terverifikasi";
    return {
      variant: "pass",
      text: `Accept: Open Gate (${sizeText})`,
    };
  }
  if (decision === "reject") {
    const reasonText = formatRejectReason(payload.reject_reason);
    return {
      variant: "fail",
      text: `Reject: ${reasonText}`,
    };
  }
  return {
    variant: "wait",
    text: "Menunggu Foto",
  };
}

export function renderSizeBadge(size) {
  if (!size) return '<span class="mono">-</span>';
  return `<span class="badge info">${escapeHtml(size)}</span>`;
}

export function renderCapBadge(item) {
  const decision = item.decision || item.status;
  if (decision === "error" || !item.bottle_detected) {
    return "";
  }
  return item.has_cap
    ? '<span class="badge fail">Tutup</span>'
    : '<span class="badge pass">Terbuka</span>';
}
