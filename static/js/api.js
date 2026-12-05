/**
 * Core HTTP, CSRF, Toast, Confirmation Modal, Clipboard Copy, and Download utilities.
 */

export function getCsrfToken() {
  const match = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
  return match ? decodeURIComponent(match[1]) : "";
}

export async function apiFetch(url, options = {}) {
  const headers = new Headers(options.headers || {});
  const method = (options.method || "GET").toUpperCase();
  if (!["GET", "HEAD", "OPTIONS"].includes(method)) {
    headers.set("X-CSRFToken", getCsrfToken());
  }
  if (!(options.body instanceof FormData) && !headers.has("Content-Type") && options.body) {
    headers.set("Content-Type", "application/json");
  }

  if (typeof navigator !== "undefined" && navigator.onLine === false) {
    throw new Error("You appear to be offline. Reconnect to the network and retry.");
  }

  let resp;
  try {
    resp = await fetch(url, {
      credentials: "same-origin",
      ...options,
      headers,
    });
  } catch (netErr) {
    throw new Error("Network connection interrupted or server unreachable. Please retry.");
  }

  if (resp.status === 204) return null;

  const contentType = resp.headers.get("content-type") || "";
  const data = contentType.includes("application/json") ? await resp.json() : await resp.text();
  if (!resp.ok) {
    const fallbackByStatus = {
      413: "Uploaded image exceeds the maximum file size limit.",
      429: "Too many requests right now. Please wait a moment and retry.",
      504: "The operation timed out on the server. Try reducing scroll distance or retry.",
      507: "Server storage is currently full or low. Free up old screenshots and retry.",
    };
    const msg =
      (typeof data === "object" && (data.error || data.detail)) ||
      fallbackByStatus[resp.status] ||
      (typeof data === "string" && data && data.length < 300 ? data : "") ||
      `Request failed (${resp.status})`;
    throw new Error(msg);
  }
  return data;
}

export function showToast(message, type = "info", action = null) {
  const container = document.getElementById("toastContainer");
  if (!container) return;

  const el = document.createElement("div");
  el.className = `toast ${type}`;

  const topRow = document.createElement("div");
  topRow.style.display = "flex";
  topRow.style.justifyContent = "space-between";
  topRow.style.alignItems = "flex-start";
  topRow.style.gap = "10px";

  const msgWrap = document.createElement("div");
  const titleMap = { success: "Success", error: "Action Notice", warning: "Warning", info: "Info" };
  const titleEl = document.createElement("div");
  titleEl.style.fontWeight = "700";
  titleEl.style.fontSize = "12px";
  titleEl.style.marginBottom = "2px";
  titleEl.textContent = titleMap[type] || "Notice";

  const bodyEl = document.createElement("div");
  bodyEl.style.fontSize = "13px";
  bodyEl.textContent = message;

  msgWrap.appendChild(titleEl);
  msgWrap.appendChild(bodyEl);

  const closeBtn = document.createElement("button");
  closeBtn.type = "button";
  closeBtn.textContent = "×";
  closeBtn.setAttribute("aria-label", "Close notification");
  closeBtn.style.cssText = "background:none;border:0;color:var(--text-muted);font-size:16px;line-height:1;cursor:pointer;padding:0 2px;";
  closeBtn.addEventListener("click", () => el.remove());

  topRow.appendChild(msgWrap);
  topRow.appendChild(closeBtn);
  el.appendChild(topRow);

  if (action && action.label && typeof action.onClick === "function") {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "btn btn-sm btn-primary";
    btn.textContent = action.label;
    btn.addEventListener("click", () => {
      action.onClick();
      el.remove();
    });
    el.appendChild(btn);
  }

  container.appendChild(el);
  setTimeout(() => {
    if (el.isConnected) el.remove();
  }, action || type === "error" ? 7500 : 4500);
}

export function confirmAction(title, message) {
  return new Promise((resolve) => {
    const modal = document.getElementById("confirmModal");
    const titleEl = document.getElementById("confirmTitle");
    const msgEl = document.getElementById("confirmMessage");
    const btnOk = document.getElementById("btnConfirmOk");
    const btnCancel = document.getElementById("btnConfirmCancel");

    titleEl.textContent = title;
    msgEl.textContent = message;
    modal.classList.remove("hidden");

    function close(result) {
      modal.classList.add("hidden");
      btnOk.removeEventListener("click", onOk);
      btnCancel.removeEventListener("click", onCancel);
      resolve(result);
    }
    function onOk() { close(true); }
    function onCancel() { close(false); }

    btnOk.addEventListener("click", onOk);
    btnCancel.addEventListener("click", onCancel);
  });
}

export function formatBytes(bytes) {
  if (!bytes || bytes < 1024) return `${bytes || 0} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

/**
 * Fetch image URL and ensure genuine PNG Blob (converting JPG via canvas if needed).
 */
export async function imageUrlToPngBlob(imageUrl) {
  const resp = await fetch(imageUrl, { credentials: "same-origin" });
  if (!resp.ok) throw new Error("Failed to fetch screenshot image for copying.");
  const srcBlob = await resp.blob();
  if (srcBlob.type === "image/png") return srcBlob;

  const bitmap = await createImageBitmap(srcBlob);
  const canvas = document.createElement("canvas");
  canvas.width = bitmap.width;
  canvas.height = bitmap.height;
  canvas.getContext("2d").drawImage(bitmap, 0, 0);
  bitmap.close?.();

  return await new Promise((resolve, reject) => {
    canvas.toBlob(
      (b) => (b ? resolve(b) : reject(new Error("Canvas PNG conversion failed."))),
      "image/png"
    );
  });
}

async function writeClipboardItemsSafely(itemsFactory, fallbackItemsFactory) {
  if (!window.isSecureContext || !navigator.clipboard || typeof window.ClipboardItem === "undefined") {
    throw new Error("Clipboard image writing requires HTTPS/localhost and ClipboardItem API support.");
  }
  try {
    await navigator.clipboard.write(itemsFactory());
  } catch (err) {
    if (typeof fallbackItemsFactory === "function") {
      const fallbackItems = await fallbackItemsFactory();
      await navigator.clipboard.write(fallbackItems);
    } else {
      throw err;
    }
  }
}

export async function copyScreenshotToClipboard(
  screenshot,
  { useGrid = false, page = null, sheet = null, successMessage = "" } = {}
) {
  if (!screenshot?.image_url) return false;

  const targetUrl = sheet
    ? `${screenshot.image_url}?sheet=${encodeURIComponent(sheet)}`
    : page
    ? `${screenshot.image_url}?page=${encodeURIComponent(page)}`
    : useGrid
    ? `${screenshot.image_url}?layout=grid`
    : screenshot.image_url;

  const fallbackDownload = () => {
    downloadScreenshotFile(screenshot, {
      format: sheet ? "ZIP_SHEETS" : page ? "PDF" : useGrid ? "PNG_GRID" : "PNG",
      pdfMode: page ? "multipage" : "continuous",
    });
  };

  if (!window.isSecureContext || !navigator.clipboard || typeof window.ClipboardItem === "undefined") {
    showToast(
      "Clipboard image writing requires HTTPS/localhost and ClipboardItem API support in your browser.",
      "error",
      { label: "Download Instead", onClick: fallbackDownload }
    );
    return false;
  }

  try {
    const blobPromise = imageUrlToPngBlob(targetUrl);
    await writeClipboardItemsSafely(
      () => [new ClipboardItem({ "image/png": blobPromise })],
      async () => [new ClipboardItem({ "image/png": await blobPromise })]
    );
    const defaultMsg = sheet
      ? `Copied Crisp Sheet ${sheet} (<=1920px clear text) to clipboard!`
      : page
      ? `Copied Page ${page} (100% crisp text size) to clipboard!`
      : useGrid
      ? "Copied readable multi-column screenshot to clipboard!"
      : "Screenshot copied to clipboard as PNG!";
    showToast(successMessage || defaultMsg, "success");
    return true;
  } catch (err) {
    const reason =
      err?.name === "NotAllowedError"
        ? "Clipboard permission was denied by the browser."
        : err?.message || "Browser refused clipboard image write.";
    showToast(`Could not copy screenshot: ${reason}`, "error", {
      label: "Download PNG Fallback",
      onClick: fallbackDownload,
    });
    return false;
  }
}

export async function copyVisibleRegionToClipboard(imgEl, containerEl, label = "Visible View") {
  if (!imgEl || !containerEl || !imgEl.naturalWidth || !imgEl.naturalHeight) {
    showToast("Wait for image preview to finish loading before copying.", "warning");
    return false;
  }

  const cRect = containerEl.getBoundingClientRect();
  const iRect = imgEl.getBoundingClientRect();
  const visLeft = Math.max(cRect.left, iRect.left);
  const visRight = Math.min(cRect.right, iRect.right);
  const visTop = Math.max(cRect.top, iRect.top);
  const visBottom = Math.min(cRect.bottom, iRect.bottom);

  if (visRight <= visLeft + 4 || visBottom <= visTop + 4) {
    showToast("No visible screenshot area is currently on screen.", "warning");
    return false;
  }

  const scaleX = imgEl.naturalWidth / Math.max(1, iRect.width);
  const scaleY = imgEl.naturalHeight / Math.max(1, iRect.height);
  const sx = Math.max(0, Math.floor((visLeft - iRect.left) * scaleX));
  const sy = Math.max(0, Math.floor((visTop - iRect.top) * scaleY));
  const sw = Math.min(imgEl.naturalWidth - sx, Math.max(1, Math.ceil((visRight - visLeft) * scaleX)));
  const sh = Math.min(imgEl.naturalHeight - sy, Math.max(1, Math.ceil((visBottom - visTop) * scaleY)));

  const canvas = document.createElement("canvas");
  canvas.width = sw;
  canvas.height = sh;
  canvas.getContext("2d").drawImage(imgEl, sx, sy, sw, sh, 0, 0, sw, sh);

  try {
    const blobPromise = new Promise((resolve, reject) => {
      canvas.toBlob(
        (b) => (b ? resolve(b) : reject(new Error("Canvas region export failed."))),
        "image/png"
      );
    });
    await writeClipboardItemsSafely(
      () => [new ClipboardItem({ "image/png": blobPromise })],
      async () => [new ClipboardItem({ "image/png": await blobPromise })]
    );
    showToast(`Copied ${label} (${sw}×${sh} px at 100% clarity)!`, "success");
    return true;
  } catch (err) {
    showToast(`Could not copy visible section: ${err?.message || err}`, "error");
    return false;
  }
}

export async function copyAllPagesRichHtmlToClipboard(screenshot, pages = null) {
  if (!screenshot?.image_url) return false;
  if (!window.isSecureContext || !navigator.clipboard || typeof window.ClipboardItem === "undefined") {
    showToast("Clipboard copying requires HTTPS/localhost and ClipboardItem API support.", "error");
    return false;
  }

  let targetPages = Array.isArray(pages) ? pages : null;
  if (!targetPages || !targetPages.length) {
    try {
      const info = await apiFetch(`/api/screenshots/${screenshot.id}/pages/`);
      targetPages = info.pages || [];
    } catch (_) {
      targetPages = [{ page: 1, total: 1, image_url: `${screenshot.image_url}?page=1` }];
    }
  }

  const escapeHtml = (str) =>
    String(str || "").replace(/[&<>"']/g, (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch]));

  const combinedPromise = imageUrlToPngBlob(`${screenshot.image_url}?layout=combined`);

  const htmlPromise = (async () => {
    const parts = [];
    const safeName = escapeHtml(screenshot.filename || "screenshot");
    for (const p of targetPages) {
      const url = p.image_url || "";
      const resp = await fetch(url, { credentials: "same-origin" });
      if (!resp.ok) throw new Error(`Failed loading section`);
      const pngBlob = await resp.blob();
      const dataUrl = await new Promise((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(String(reader.result));
        reader.onerror = () => reject(new Error("Failed encoding page for HTML clipboard."));
        reader.readAsDataURL(pngBlob);
      });
      const label = p.sheet ? `Sheet ${p.sheet} of ${p.total}` : `Page ${p.page} of ${p.total}`;
      parts.push(
        `<div style="margin-bottom:18px;font-family:system-ui,sans-serif;">` +
          `<div style="font-size:13px;font-weight:600;margin-bottom:6px;">${safeName} — ${label}</div>` +
          `<img src="${dataUrl}" alt="${label}" style="max-width:100%;height:auto;display:block;border:1px solid #334155;" />` +
        `</div>`
      );
    }
    return new Blob([`<div>${parts.join("")}</div>`], { type: "text/html" });
  })();

  try {
    await writeClipboardItemsSafely(
      () => [new ClipboardItem({ "text/html": htmlPromise, "image/png": combinedPromise })],
      async () => [
        new ClipboardItem({
          "text/html": await htmlPromise,
          "image/png": await combinedPromise,
        }),
      ]
    );
    showToast(
      `Copied COMPLETE screenshot (${targetPages.length} crisp sections! Paste in Docs/Word for 100% stacked pages, or use Copy Page 1 -> Next for ChatGPT).`,
      "success"
    );
    return true;
  } catch (_) {
    try {
      const singlePromise = imageUrlToPngBlob(`${screenshot.image_url}?layout=combined`);
      await writeClipboardItemsSafely(
        () => [new ClipboardItem({ "image/png": singlePromise })],
        async () => [new ClipboardItem({ "image/png": await singlePromise })]
      );
      showToast("Copied complete widescreen screenshot PNG! Paste with Ctrl+V (or use Copy Sections 1..N for 1:1 ChatGPT paste).", "success");
      return true;
    } catch (err) {
      showToast(`Could not copy complete screenshot: ${err?.message || err}`, "error");
      return false;
    }
  }
}

export async function saveAllCrispPngsDirectly(screenshot, items, kind = "sheet") {
  if (!screenshot || !Array.isArray(items) || !items.length) return;
  const cleanBase = (screenshot.filename || "screenshot").replace(/\.[^.]+$/, "");
  for (let i = 0; i < items.length; i++) {
    const it = items[i];
    const num = String(kind === "sheet" ? it.sheet : it.page).padStart(2, "0");
    const resp = await fetch(it.image_url, { credentials: "same-origin" });
    if (!resp.ok) throw new Error(`Failed saving ${kind} ${num}`);
    const blob = await resp.blob();
    const objUrl = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = objUrl;
    a.download = `${cleanBase}-${kind}-${num}.png`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(objUrl), 1500);
    await new Promise((r) => setTimeout(r, 160));
  }
  showToast(`Saved all ${items.length} clear PNG files! Select them in Downloads to drop all at once.`, "success");
}

export async function downloadScreenshotFile(
  screenshot,
  {
    format = "PNG",
    quality = 92,
    filename = "",
    pdfMode = "continuous",
    cols = "",
    fitWidth = 0,
    includeLabels = false,
    sharpness = 0,
    contrast = 0,
    brightness = 0,
    denoise = 0,
  } = {}
) {
  if (!screenshot?.download_url) return;
  const params = new URLSearchParams({
    format,
    quality: String(quality),
    pdf_mode: pdfMode,
  });
  if (filename) params.set("filename", filename);
  if (cols) params.set("cols", String(cols));
  if (fitWidth && Number(fitWidth) > 0) params.set("fit_width", String(fitWidth));
  if (includeLabels) params.set("include_labels", "1");
  if (sharpness) params.set("sharpness", String(sharpness));
  if (contrast) params.set("contrast", String(contrast));
  if (brightness) params.set("brightness", String(brightness));
  if (denoise) params.set("denoise", String(denoise));

  const url = `${screenshot.download_url}?${params.toString()}`;
  const resp = await fetch(url, { credentials: "same-origin" });
  if (!resp.ok) {
    const text = await resp.text().catch(() => "");
    throw new Error(text || `Download failed (${resp.status})`);
  }

  const blob = await resp.blob();
  const upperFmt = format.toUpperCase();
  const ext = upperFmt.startsWith("PDF")
    ? "pdf"
    : upperFmt === "ZIP_PAGES" || upperFmt === "ZIP_SHEETS"
    ? "zip"
    : upperFmt.startsWith("JPG")
    ? "jpg"
    : "png";
  const cleanBase = (filename || screenshot.filename || "screenshot").replace(/\.(png|jpg|jpeg|pdf|zip)$/i, "");
  const suffix = upperFmt.endsWith("_GRID")
    ? "-readable-grid"
    : upperFmt === "ZIP_SHEETS"
    ? "-crisp-sheets"
    : upperFmt === "ZIP_PAGES"
    ? "-pages"
    : "";
  const downloadName = `${cleanBase}${suffix}.${ext}`;

  const objectUrl = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = objectUrl;
  a.download = downloadName;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(objectUrl), 1500);
  showToast(`Downloaded ${downloadName}`, "success");
}
