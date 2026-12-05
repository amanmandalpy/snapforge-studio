import { normalizeServerUrl } from "./utils/api_client.js";

const $ = (id) => document.getElementById(id);

const captureView = $("captureView");
const settingsView = $("settingsView");
const connBadge = $("connBadge");
const progressCard = $("progressCard");
const errorCard = $("errorCard");
const previewCard = $("previewCard");

let currentState = null;

async function loadSettingsIntoForm() {
  const stored = await chrome.storage.local.get(["snapforgeSettings"]);
  const cfg = {
    serverUrl: "http://127.0.0.1:8000",
    apiToken: "",
    autoUpload: true,
    maxScrollPx: 30000,
    maxDurationSec: 90,
    ...(stored.snapforgeSettings || {}),
  };
  $("inputServerUrl").value = cfg.serverUrl;
  $("inputApiToken").value = cfg.apiToken;
  $("inputMaxScroll").value = cfg.maxScrollPx;
  $("inputMaxDuration").value = cfg.maxDurationSec;
  $("inputAutoUpload").checked = Boolean(cfg.autoUpload);

  if (cfg.apiToken) {
    connBadge.textContent = "Token Set";
    connBadge.classList.add("ok");
  } else {
    connBadge.textContent = "Local";
    connBadge.classList.remove("ok");
  }
}

function renderState(state) {
  currentState = state || {};
  const status = currentState.status || "idle";
  const isActive = ["capturing", "paused", "stitching", "uploading"].includes(status);

  if (isActive) {
    progressCard.classList.remove("hidden");
    $("statusBadge").textContent = status.toUpperCase();
    $("statusPct").textContent = `${currentState.progress || 0}%`;
    $("progressFill").style.width = `${currentState.progress || 0}%`;
    $("statusMsg").textContent = currentState.message || "Working...";
    const bottomLabel = currentState.isAtBottom ? " · At Bottom" : "";
    $("scrollMetrics").textContent =
      currentState.totalHeight > 0
        ? `Scroll Y: ${currentState.currentY}px / ${currentState.totalHeight}px (${currentState.containerLabel || "window"}) · Views: ${currentState.tilesCount}${bottomLabel}`
        : "";
    const isManual = currentState.mode === "manual";
    $("autoControlsRow").classList.toggle("hidden", isManual);
    $("manualControlsRow").classList.toggle("hidden", !isManual);
    if (isManual) {
      const isPaused = status === "paused";
      const busy = status === "stitching" || status === "uploading";
      $("btnManualPause").classList.toggle("hidden", isPaused);
      $("btnManualResume").classList.toggle("hidden", !isPaused);
      $("btnManualCaptureView").disabled = busy;
      $("btnManualReset").disabled = busy;
      $("btnManualFinish").disabled = busy;
      $("chkExtManualAutoScroll").checked = currentState.autoOnScroll !== false;
    } else {
      $("btnPauseResume").textContent = status === "paused" ? "Resume" : "Pause";
      $("btnPauseResume").disabled = status === "stitching" || status === "uploading";
    }
  } else {
    progressCard.classList.add("hidden");
  }

  if (status === "failed" && currentState.error) {
    errorCard.textContent = currentState.error;
    errorCard.classList.remove("hidden");
  } else {
    errorCard.classList.add("hidden");
  }

  if (currentState.lastCapture?.dataUrl) {
    const cap = currentState.lastCapture;
    previewCard.classList.remove("hidden");
    $("previewImg").src = cap.dataUrl;
    $("previewMeta").textContent = `${cap.width} × ${cap.height} px`;

    const warn = $("previewWarn");
    if (cap.isPartial && cap.partialReason) {
      warn.textContent = `Partial capture: ${cap.partialReason}`;
      warn.classList.remove("hidden");
    } else if (cap.uploadWarning) {
      warn.textContent = cap.uploadWarning;
      warn.classList.remove("hidden");
    } else {
      warn.classList.add("hidden");
    }

    $("btnSyncOrOpen").textContent = cap.uploaded?.open_url ? "Open in Studio" : "Sync to Studio";
  }
}

async function init() {
  await loadSettingsIntoForm();
  const stateResp = await chrome.runtime.sendMessage({ type: "GET_STATE" });
  const stored = await chrome.storage.local.get(["snapforgeLastCapture"]);
  const initialState = stateResp?.state || {};
  if (!initialState.lastCapture && stored.snapforgeLastCapture) {
    initialState.lastCapture = stored.snapforgeLastCapture;
  }
  renderState(initialState);
}

chrome.runtime.onMessage.addListener((msg) => {
  if (msg?.type === "STATE_UPDATE") {
    renderState(msg.state);
  }
});

$("toggleSettingsBtn").addEventListener("click", () => {
  captureView.classList.add("hidden");
  settingsView.classList.remove("hidden");
});

$("backToMainBtn").addEventListener("click", () => {
  settingsView.classList.add("hidden");
  captureView.classList.remove("hidden");
});

$("btnCaptureVisible").addEventListener("click", () => {
  chrome.runtime.sendMessage({ type: "CAPTURE_VISIBLE" });
});

$("btnCaptureFull").addEventListener("click", () => {
  chrome.runtime.sendMessage({ type: "CAPTURE_FULL_PAGE" });
});

$("btnStartManual").addEventListener("click", () => {
  chrome.runtime.sendMessage({ type: "START_MANUAL_CAPTURE" });
});

$("btnManualCaptureView").addEventListener("click", () => {
  chrome.runtime.sendMessage({ type: "CAPTURE_CURRENT_VIEW" });
});

$("btnManualPause").addEventListener("click", () => {
  chrome.runtime.sendMessage({ type: "PAUSE_CAPTURE" });
});

$("btnManualResume").addEventListener("click", () => {
  chrome.runtime.sendMessage({ type: "RESUME_CAPTURE" });
});

$("btnManualReset").addEventListener("click", () => {
  chrome.runtime.sendMessage({ type: "RESET_CAPTURE" });
});

$("btnManualFinish").addEventListener("click", () => {
  chrome.runtime.sendMessage({ type: "FINISH_MANUAL_CAPTURE" });
});

$("btnManualCancel").addEventListener("click", () => {
  chrome.runtime.sendMessage({ type: "CANCEL_CAPTURE" });
});

$("chkExtManualAutoScroll").addEventListener("change", (e) => {
  chrome.runtime.sendMessage({
    type: "TOGGLE_MANUAL_AUTO_SCROLL",
    enabled: Boolean(e.target.checked),
  });
});

$("btnCaptureArea").addEventListener("click", () => {
  chrome.runtime.sendMessage({ type: "CAPTURE_AREA" });
  window.close();
});

$("btnPauseResume").addEventListener("click", () => {
  const isPaused = currentState?.status === "paused";
  chrome.runtime.sendMessage({ type: isPaused ? "RESUME_CAPTURE" : "PAUSE_CAPTURE" });
});

$("btnCancel").addEventListener("click", () => {
  chrome.runtime.sendMessage({ type: "CANCEL_CAPTURE" });
});

$("btnRestart").addEventListener("click", () => {
  chrome.runtime.sendMessage({ type: "RESTART_CAPTURE" });
});

$("btnCopy").addEventListener("click", async () => {
  const dataUrl = currentState?.lastCapture?.dataUrl;
  if (!dataUrl) return;
  try {
    const blob = await (await fetch(dataUrl)).blob();
    await navigator.clipboard.write([new ClipboardItem({ "image/png": blob })]);
    $("btnCopy").textContent = "Copied!";
    setTimeout(() => ($("btnCopy").textContent = "Copy"), 1600);
  } catch (err) {
    errorCard.textContent = `Clipboard copy failed: ${err?.message || "Permission denied"}. Use Download PNG.`;
    errorCard.classList.remove("hidden");
  }
});

$("btnDownload").addEventListener("click", () => {
  const cap = currentState?.lastCapture;
  if (!cap?.dataUrl) return;
  const a = document.createElement("a");
  a.href = cap.dataUrl;
  a.download = `snapforge-ext-${Date.now()}.png`;
  a.click();
});

$("btnSyncOrOpen").addEventListener("click", async () => {
  const cap = currentState?.lastCapture;
  if (!cap) return;
  if (cap.uploaded?.open_url) {
    chrome.tabs.create({ url: `${normalizeServerUrl(cap.serverUrl)}${cap.uploaded.open_url}` });
    return;
  }
  const resp = await chrome.runtime.sendMessage({ type: "UPLOAD_LAST" });
  if (!resp?.ok) {
    errorCard.textContent = resp?.error || "Sync failed. Check Settings → API Token.";
    errorCard.classList.remove("hidden");
  } else if (resp.uploaded?.open_url) {
    const stored = await chrome.storage.local.get(["snapforgeSettings"]);
    const base = normalizeServerUrl(stored.snapforgeSettings?.serverUrl);
    chrome.tabs.create({ url: `${base}${resp.uploaded.open_url}` });
  }
});

async function ensureServerOriginPermission(serverUrl) {
  try {
    const parsed = new URL(normalizeServerUrl(serverUrl));
    if (["127.0.0.1", "localhost"].includes(parsed.hostname) && parsed.port === "8000") {
      return true;
    }
    if (chrome.permissions?.request) {
      return await chrome.permissions.request({ origins: [`${parsed.origin}/*`] });
    }
  } catch (_) {
    return false;
  }
  return true;
}

$("btnSaveSettings").addEventListener("click", async () => {
  const normalizedUrl = normalizeServerUrl($("inputServerUrl").value);
  await ensureServerOriginPermission(normalizedUrl);
  const cfg = {
    serverUrl: normalizedUrl,
    apiToken: $("inputApiToken").value.trim(),
    maxScrollPx: Math.min(160000, Math.max(2000, Number($("inputMaxScroll").value) || 30000)),
    maxDurationSec: Math.max(15, Number($("inputMaxDuration").value) || 90),
    autoUpload: $("inputAutoUpload").checked,
  };
  await chrome.storage.local.set({ snapforgeSettings: cfg });
  await loadSettingsIntoForm();
  $("settingsStatus").style.color = "#34d399";
  $("settingsStatus").textContent = "Settings saved.";
});

$("btnTestConn").addEventListener("click", async () => {
  $("settingsStatus").style.color = "#94a3b8";
  $("settingsStatus").textContent = "Testing connection...";
  const targetUrl = $("inputServerUrl").value;
  await ensureServerOriginPermission(targetUrl);
  const resp = await chrome.runtime.sendMessage({
    type: "TEST_CONNECTION",
    serverUrl: $("inputServerUrl").value,
    apiToken: $("inputApiToken").value.trim(),
  });
  if (resp?.ok) {
    $("settingsStatus").style.color = "#34d399";
    $("settingsStatus").textContent = `Connected as ${resp.data.username}!`;
    connBadge.textContent = "Connected";
    connBadge.classList.add("ok");
  } else {
    $("settingsStatus").style.color = "#fca5a5";
    $("settingsStatus").textContent = resp?.error || "Connection failed.";
  }
});

init();
