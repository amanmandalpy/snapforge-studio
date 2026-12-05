import { normalizeServerUrl, pingServer, uploadScreenshot } from "./utils/api_client.js";
import { computeNextScrollY } from "./utils/stitcher_math.js";

const DEFAULT_SETTINGS = {
  serverUrl: "http://127.0.0.1:8000",
  apiToken: "",
  autoUpload: true,
  maxScrollPx: 30000,
  maxDurationSec: 90,
  scrollDelayMs: 380,
};

let captureState = {
  status: "idle", // idle | capturing | paused | stitching | uploading | completed | partial | cancelled | failed
  mode: null,
  progress: 0,
  currentY: 0,
  totalHeight: 0,
  capturedHeight: 0,
  tilesCount: 0,
  isAtBottom: false,
  containerLabel: "window",
  autoOnScroll: true,
  message: "",
  error: "",
  lastCapture: null,
  tabId: null,
  windowId: null,
};

let controlFlag = "run"; // run | pause | cancel
let lastCaptureTabTs = 0;

let manualSession = {
  active: false,
  tabId: null,
  windowId: null,
  url: "",
  title: "",
  paused: false,
  autoOnScroll: true,
  stickyFrozen: false,
  frames: [],
  metrics: null,
};
let manualQueue = Promise.resolve();

function enqueueManualTask(fn) {
  manualQueue = manualQueue.then(fn).catch((err) => {
    setState({
      status: "failed",
      error: err?.message || String(err),
      message: "Manual scroll capture error.",
    });
  });
  return manualQueue;
}

function sleep(ms) {
  return new Promise((r) => setTimeout(r, ms));
}

async function getSettings() {
  const stored = await chrome.storage.local.get(["snapforgeSettings"]);
  return { ...DEFAULT_SETTINGS, ...(stored.snapforgeSettings || {}) };
}

function broadcastState() {
  chrome.runtime.sendMessage({ type: "STATE_UPDATE", state: captureState }).catch(() => {});
  chrome.storage.local.set({ snapforgeCaptureState: captureState }).catch(() => {});
}

function setState(patch) {
  captureState = { ...captureState, ...patch };
  broadcastState();
}

async function ensureOffscreenDocument() {
  const existing = await chrome.offscreen.hasDocument();
  if (!existing) {
    await chrome.offscreen.createDocument({
      url: "offscreen.html",
      reasons: ["BLOBS"],
      justification: "Stitch scrolling webpage tiles and crop selected regions onto HTML5 Canvas.",
    });
  }
}

async function sendOffscreen(payload) {
  await ensureOffscreenDocument();
  const resp = await chrome.runtime.sendMessage({ target: "offscreen", ...payload });
  if (!resp?.ok) {
    throw new Error(resp?.error || "Offscreen canvas operation failed.");
  }
  return resp;
}

async function ensureContentScript(tabId) {
  try {
    const ping = await chrome.tabs.sendMessage(tabId, { type: "PING" });
    if (ping?.ok) return;
  } catch (_) {}
  await chrome.scripting.insertCSS({ target: { tabId }, files: ["content.css"] });
  await chrome.scripting.executeScript({ target: { tabId }, files: ["content.js"] });
}

/**
 * Throttled wrapper around chrome.tabs.captureVisibleTab respecting Chrome's
 * MAX_CAPTURE_VISIBLE_TAB_CALLS_PER_SECOND quota (~2 calls/sec).
 */
async function safeCaptureVisibleTab(windowId) {
  const minInterval = 600;
  const elapsed = Date.now() - lastCaptureTabTs;
  if (elapsed < minInterval) {
    await sleep(minInterval - elapsed);
  }

  for (let attempt = 0; attempt < 3; attempt++) {
    try {
      lastCaptureTabTs = Date.now();
      return await chrome.tabs.captureVisibleTab(windowId, { format: "png" });
    } catch (err) {
      const msg = String(err?.message || err);
      if (msg.includes("MAX_CAPTURE_VISIBLE_TAB_CALLS_PER_SECOND") && attempt < 2) {
        await sleep(750);
        continue;
      }
      throw err;
    }
  }
  throw new Error("Could not capture tab after retries.");
}

async function getActiveTab() {
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  if (!tab?.id) throw new Error("No active browser tab found.");
  if (tab.url && /^(chrome|chrome-extension|edge|about):/i.test(tab.url)) {
    throw new Error("Chrome security prevents capturing internal browser pages.");
  }
  return tab;
}

async function finalizeAndMaybeUpload({
  dataUrl,
  width,
  height,
  captureType,
  sourceUrl,
  title,
  viewportWidth,
  viewportHeight,
  isPartial = false,
  partialReason = "",
}) {
  const settings = await getSettings();
  let uploaded = null;
  let uploadWarning = "";

  if (settings.autoUpload && settings.apiToken) {
    setState({ status: "uploading", message: "Syncing screenshot with SnapForge Studio..." });
    try {
      const cleanName = (title || "chrome-tab")
        .replace(/[^a-zA-Z0-9._ -]+/g, "_")
        .trim()
        .slice(0, 60);
      uploaded = await uploadScreenshot(settings.serverUrl, settings.apiToken, {
        image_data: dataUrl,
        image_format: "PNG",
        capture_type: captureType,
        source_url: sourceUrl || "",
        filename: cleanName || "extension-capture",
        viewport_preset: "custom",
        viewport_width: viewportWidth || width,
        viewport_height: viewportHeight || height,
        is_partial: isPartial,
        partial_reason: partialReason,
      });
    } catch (err) {
      uploadWarning = err?.message || "Sync failed; kept locally in extension.";
    }
  }

  const lastCapture = {
    dataUrl,
    width,
    height,
    sourceUrl,
    title,
    captureType,
    isPartial,
    partialReason,
    uploaded,
    uploadWarning,
    serverUrl: normalizeServerUrl(settings.serverUrl),
    capturedAt: new Date().toISOString(),
  };

  await chrome.storage.local.set({ snapforgeLastCapture: lastCapture });
  setState({
    status: isPartial ? "partial" : "completed",
    progress: 100,
    message: isPartial
      ? `Partial capture saved: ${partialReason}`
      : uploadWarning
      ? `Captured locally (${uploadWarning})`
      : uploaded
      ? "Captured and synced to SnapForge Studio!"
      : "Captured successfully!",
    lastCapture,
    error: "",
  });
}

async function runVisibleCapture() {
  const tab = await getActiveTab();
  setState({
    status: "capturing",
    mode: "visible",
    progress: 35,
    error: "",
    message: "Capturing visible viewport...",
    tabId: tab.id,
    windowId: tab.windowId,
  });

  const dataUrl = await safeCaptureVisibleTab(tab.windowId);
  const dims = await sendOffscreen({
    type: "CROP_IMAGE",
    dataUrl,
    rect: { x: 0, y: 0, width: 99999, height: 99999 },
    dpr: 1,
  });

  await finalizeAndMaybeUpload({
    dataUrl: dims.dataUrl,
    width: dims.width,
    height: dims.height,
    captureType: "extension",
    sourceUrl: tab.url,
    title: tab.title,
    viewportWidth: tab.width,
    viewportHeight: tab.height,
  });
}

async function runAreaCapture() {
  const tab = await getActiveTab();
  await ensureContentScript(tab.id);
  setState({
    status: "capturing",
    mode: "selected_area",
    progress: 20,
    error: "",
    message: "Drag on the webpage to select your area...",
    tabId: tab.id,
    windowId: tab.windowId,
  });

  const sel = await chrome.tabs.sendMessage(tab.id, { type: "START_AREA_SELECTION" });
  if (sel?.cancelled) {
    setState({ status: "cancelled", message: "Area selection cancelled." });
    return;
  }

  setState({ progress: 65, message: "Capturing selected region..." });
  await sleep(120);
  const rawDataUrl = await safeCaptureVisibleTab(tab.windowId);
  const cropped = await sendOffscreen({
    type: "CROP_IMAGE",
    dataUrl: rawDataUrl,
    rect: sel.rect,
    dpr: sel.dpr || 1,
  });

  await finalizeAndMaybeUpload({
    dataUrl: cropped.dataUrl,
    width: cropped.width,
    height: cropped.height,
    captureType: "selected_area",
    sourceUrl: tab.url,
    title: tab.title,
    viewportWidth: Math.round(sel.rect.width),
    viewportHeight: Math.round(sel.rect.height),
  });
}

async function runFullPageScrollCapture() {
  const tab = await getActiveTab();
  const settings = await getSettings();
  await ensureContentScript(tab.id);

  controlFlag = "run";
  setState({
    status: "capturing",
    mode: "full_page",
    progress: 5,
    currentY: 0,
    totalHeight: 0,
    capturedHeight: 0,
    tilesCount: 0,
    error: "",
    message: "Preparing webpage for auto-scroll capture...",
    tabId: tab.id,
    windowId: tab.windowId,
  });

  const startedAt = Date.now();
  let pausedDurationMs = 0;
  let stickyFrozen = false;
  let isPartial = false;
  let partialReason = "";

  try {
    const prep = await chrome.tabs.sendMessage(tab.id, { type: "PREPARE_CAPTURE" });
    if (!prep?.ok) throw new Error(prep?.error || "Could not inspect page dimensions.");

    const metrics = prep.metrics;
    let liveMetrics = metrics;
    const dpr = metrics.dpr || 1;
    const maxScrollPx = Number(settings.maxScrollPx) || 60000;
    const maxCanvasHeight = Math.min(32000, Math.round((maxScrollPx + metrics.clientHeight) * dpr));

    await sendOffscreen({
      type: "INIT_STITCH",
      width: Math.round((metrics.rect ? metrics.rect.width : metrics.clientWidth) * dpr),
      estimatedHeight: Math.round(metrics.scrollHeight * dpr),
      maxHeight: maxCanvasHeight,
    });

    let currentY = 0;
    let tilesCount = 0;
    let stagnant = 0;

    while (true) {
      while (controlFlag === "pause") {
        if (captureState.status !== "paused") {
          setState({ status: "paused", message: "Capture paused. Click Resume to continue." });
          await chrome.tabs.sendMessage(tab.id, {
            type: "UPDATE_HUD",
            pct: captureState.progress,
            text: "Paused — click Resume to continue",
            paused: true,
            mode: "auto",
          });
        }
        const pStart = Date.now();
        await sleep(250);
        pausedDurationMs += Date.now() - pStart;
      }

      if (controlFlag === "cancel") {
        setState({ status: "cancelled", message: "Full-page capture cancelled." });
        return;
      }

      const activeSec = (Date.now() - startedAt - pausedDurationMs) / 1000;
      if (activeSec >= (Number(settings.maxDurationSec) || 90)) {
        isPartial = true;
        partialReason = `Reached max capture time (${settings.maxDurationSec}s).`;
        break;
      }

      // Hide HUD momentarily so it does not appear in the screenshot
      await chrome.tabs.sendMessage(tab.id, { type: "HIDE_HUD" });
      const tileDataUrl = await safeCaptureVisibleTab(tab.windowId);
      await chrome.tabs.sendMessage(tab.id, { type: "SHOW_HUD" });

      const addResp = await sendOffscreen({
        type: "ADD_TILE",
        dataUrl: tileDataUrl,
        scrollY: currentY,
        dpr,
        cropRect: liveMetrics.mode === "element" ? liveMetrics.rect : null,
      });
      tilesCount += 1;

      if (!stickyFrozen) {
        await chrome.tabs.sendMessage(tab.id, { type: "FREEZE_STICKY" });
        stickyFrozen = true;
      }

      const capturedBottom = Math.min(liveMetrics.scrollHeight, currentY + liveMetrics.clientHeight);
      const pct = Math.min(
        92,
        Math.round((capturedBottom / Math.max(1, Math.min(liveMetrics.scrollHeight, maxScrollPx))) * 90)
      );

      setState({
        status: "capturing",
        progress: pct,
        currentY,
        totalHeight: liveMetrics.scrollHeight,
        capturedHeight: capturedBottom,
        tilesCount,
        isAtBottom: capturedBottom >= liveMetrics.scrollHeight - 2,
        containerLabel: liveMetrics.containerLabel || "window",
        message: `Capturing ${capturedBottom} / ${liveMetrics.scrollHeight} px (${tilesCount} sections)...`,
      });
      await chrome.tabs.sendMessage(tab.id, {
        type: "UPDATE_HUD",
        pct,
        text: `${capturedBottom} / ${liveMetrics.scrollHeight} px · ${tilesCount} sections`,
        paused: false,
        mode: "auto",
      });

      if (addResp.truncated) {
        isPartial = true;
        partialReason = `Reached max extension canvas height (${maxCanvasHeight}px).`;
        break;
      }

      if (currentY + liveMetrics.clientHeight >= liveMetrics.scrollHeight - 2) {
        await sleep(320);
        const recheck = await chrome.tabs.sendMessage(tab.id, { type: "SCROLL_TO", y: currentY });
        if (recheck.metrics.scrollHeight <= liveMetrics.scrollHeight + 4) {
          break;
        }
        liveMetrics = recheck.metrics;
      }

      if (currentY >= maxScrollPx) {
        isPartial = true;
        partialReason = `Reached max scroll distance (${maxScrollPx}px).`;
        break;
      }

      const nextY = computeNextScrollY(
        currentY,
        liveMetrics.clientHeight,
        liveMetrics.scrollHeight,
        maxScrollPx,
        0.1
      );
      if (nextY <= currentY) {
        stagnant += 1;
        if (stagnant >= 2) break;
      }

      const scrollResp = await chrome.tabs.sendMessage(tab.id, { type: "SCROLL_TO", y: nextY });
      liveMetrics = scrollResp.metrics;
      if (liveMetrics.scrollY <= currentY) {
        stagnant += 1;
        if (stagnant >= 2) break;
      } else {
        stagnant = 0;
        currentY = liveMetrics.scrollY;
      }

      await sleep(Number(settings.scrollDelayMs) || 350);
    }

    setState({ status: "stitching", progress: 95, message: "Stitching final continuous image..." });
    const stitched = await sendOffscreen({ type: "FINALIZE_STITCH" });
    if (stitched.isPartial && !isPartial) {
      isPartial = true;
      partialReason = "Truncated at max canvas size.";
    }

    await finalizeAndMaybeUpload({
      dataUrl: stitched.dataUrl,
      width: stitched.width,
      height: stitched.height,
      captureType: "extension",
      sourceUrl: tab.url,
      title: tab.title,
      viewportWidth: liveMetrics.clientWidth,
      viewportHeight: liveMetrics.clientHeight,
      isPartial,
      partialReason,
    });
  } finally {
    await chrome.tabs.sendMessage(tab.id, { type: "RESTORE_PAGE" }).catch(() => {});
  }
}

async function captureManualFrameInternal(metrics, { force = false } = {}) {
  if (!manualSession.active || !metrics) return;
  const scrollY = Math.max(0, Math.round(metrics.scrollY || 0));
  const existingIdx = manualSession.frames.findIndex((f) => Math.abs(f.scrollY - scrollY) <= 4);
  if (existingIdx >= 0 && !force) {
    return;
  }

  await chrome.tabs.sendMessage(manualSession.tabId, { type: "HIDE_HUD" }).catch(() => {});
  const dataUrl = await safeCaptureVisibleTab(manualSession.windowId);
  await chrome.tabs.sendMessage(manualSession.tabId, { type: "SHOW_HUD" }).catch(() => {});

  if (!manualSession.stickyFrozen) {
    await chrome.tabs.sendMessage(manualSession.tabId, { type: "FREEZE_STICKY" }).catch(() => {});
    manualSession.stickyFrozen = true;
  }

  const frameObj = {
    scrollY,
    dataUrl,
    dpr: metrics.dpr || 1,
    cropRect: metrics.mode === "element" ? metrics.rect : null,
  };
  if (existingIdx >= 0) {
    manualSession.frames[existingIdx] = frameObj;
  } else {
    manualSession.frames.push(frameObj);
  }
  manualSession.metrics = metrics;

  const pct = Math.min(
    99,
    Math.round(((scrollY + metrics.clientHeight) / Math.max(1, metrics.scrollHeight)) * 100)
  );
  const statusText = metrics.isAtBottom
    ? `At Bottom · ${manualSession.frames.length} view(s) captured`
    : `Scroll Y: ${scrollY}px · ${manualSession.frames.length} view(s) captured`;

  setState({
    status: manualSession.paused ? "paused" : "capturing",
    mode: "manual",
    progress: pct,
    currentY: scrollY,
    totalHeight: metrics.scrollHeight,
    capturedHeight: Math.min(metrics.scrollHeight, scrollY + metrics.clientHeight),
    tilesCount: manualSession.frames.length,
    isAtBottom: Boolean(metrics.isAtBottom),
    containerLabel: metrics.containerLabel || "window",
    autoOnScroll: manualSession.autoOnScroll,
    message: statusText,
  });

  await chrome.tabs
    .sendMessage(manualSession.tabId, {
      type: "UPDATE_HUD",
      pct,
      text: `${statusText} (${metrics.containerLabel || "window"})`,
      paused: manualSession.paused,
      mode: "manual",
      isAtBottom: Boolean(metrics.isAtBottom),
    })
    .catch(() => {});
}

async function runManualScrollSession({ scrollToTop = false } = {}) {
  const tab = await getActiveTab();
  await ensureContentScript(tab.id);

  manualSession = {
    active: true,
    tabId: tab.id,
    windowId: tab.windowId,
    url: tab.url || "",
    title: tab.title || "manual-capture",
    paused: false,
    autoOnScroll: true,
    stickyFrozen: false,
    frames: [],
    metrics: null,
  };

  setState({
    status: "capturing",
    mode: "manual",
    progress: 0,
    currentY: 0,
    totalHeight: 0,
    capturedHeight: 0,
    tilesCount: 0,
    isAtBottom: false,
    containerLabel: "window",
    autoOnScroll: true,
    error: "",
    message: "Starting manual scroll capture...",
    tabId: tab.id,
    windowId: tab.windowId,
  });

  const resp = await chrome.tabs.sendMessage(tab.id, {
    type: "START_MANUAL_CAPTURE",
    scrollToTop,
  });
  if (!resp?.ok) throw new Error(resp?.error || "Could not start manual scroll session.");

  manualSession.metrics = resp.metrics;
  await enqueueManualTask(() => captureManualFrameInternal(resp.metrics, { force: true }));
}

async function finishManualScrollSession() {
  if (!manualSession.active) return;
  const tabId = manualSession.tabId;
  const sessionUrl = manualSession.url;
  const sessionTitle = manualSession.title;

  try {
    const latest = await chrome.tabs.sendMessage(tabId, { type: "GET_METRICS" }).catch(() => null);
    if (latest?.ok && !manualSession.paused) {
      await enqueueManualTask(() => captureManualFrameInternal(latest.metrics, { force: false }));
    }
    const frames = manualSession.frames.slice();
    const lastMetrics = manualSession.metrics || { clientWidth: 1280, clientHeight: 800 };

    manualSession.active = false;
    await chrome.tabs.sendMessage(tabId, { type: "STOP_MANUAL_CAPTURE" }).catch(() => {});
    await chrome.tabs.sendMessage(tabId, { type: "RESTORE_PAGE" }).catch(() => {});

    if (!frames.length) {
      setState({ status: "failed", error: "No frames were captured.", message: "Nothing captured." });
      return;
    }

    setState({ status: "stitching", progress: 95, message: "Stitching manual scroll views..." });
    const stitched = await sendOffscreen({
      type: "STITCH_MANUAL_FRAMES",
      frames,
      maxHeight: 32000,
    });

    await finalizeAndMaybeUpload({
      dataUrl: stitched.dataUrl,
      width: stitched.width,
      height: stitched.height,
      captureType: "extension",
      sourceUrl: sessionUrl,
      title: sessionTitle,
      viewportWidth: lastMetrics.clientWidth,
      viewportHeight: lastMetrics.clientHeight,
      isPartial: Boolean(stitched.isPartial),
      partialReason: stitched.isPartial ? "Reached 32,000px extension canvas limit." : "",
    });
  } catch (err) {
    manualSession.active = false;
    await chrome.tabs.sendMessage(tabId, { type: "RESTORE_PAGE" }).catch(() => {});
    setState({
      status: "failed",
      error: err?.message || String(err),
      message: "Manual stitch failed.",
    });
  }
}

chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
  (async () => {
    if (message.type === "GET_STATE") {
      sendResponse({ ok: true, state: captureState });
      return;
    }
    if (message.type === "CAPTURE_VISIBLE") {
      runVisibleCapture().catch((err) =>
        setState({ status: "failed", error: err?.message || String(err), message: "Capture failed." })
      );
      sendResponse({ ok: true });
      return;
    }
    if (message.type === "CAPTURE_AREA") {
      runAreaCapture().catch((err) =>
        setState({ status: "failed", error: err?.message || String(err), message: "Area capture failed." })
      );
      sendResponse({ ok: true });
      return;
    }
    if (message.type === "CAPTURE_FULL_PAGE") {
      runFullPageScrollCapture().catch((err) =>
        setState({ status: "failed", error: err?.message || String(err), message: "Scroll capture failed." })
      );
      sendResponse({ ok: true });
      return;
    }
    if (message.type === "START_MANUAL_CAPTURE") {
      runManualScrollSession({ scrollToTop: Boolean(message.scrollToTop) }).catch((err) =>
        setState({
          status: "failed",
          error: err?.message || String(err),
          message: "Manual capture start failed.",
        })
      );
      sendResponse({ ok: true });
      return;
    }
    if (message.type === "MANUAL_SCROLL_EVENT") {
      if (manualSession.active && message.metrics) {
        manualSession.metrics = message.metrics;
        const m = message.metrics;
        const pct = Math.min(
          99,
          Math.round(((m.scrollY + m.clientHeight) / Math.max(1, m.scrollHeight)) * 100)
        );
        if (!manualSession.paused && manualSession.autoOnScroll) {
          enqueueManualTask(() => captureManualFrameInternal(m, { force: false }));
        } else {
          setState({
            currentY: m.scrollY,
            totalHeight: m.scrollHeight,
            isAtBottom: Boolean(m.isAtBottom),
            progress: pct,
          });
          chrome.tabs
            .sendMessage(manualSession.tabId, {
              type: "UPDATE_HUD",
              pct,
              text: manualSession.paused
                ? `Paused at ${m.scrollY}px · ${manualSession.frames.length} views`
                : `Scroll Y: ${m.scrollY}px · ${manualSession.frames.length} views`,
              paused: manualSession.paused,
              mode: "manual",
              isAtBottom: Boolean(m.isAtBottom),
            })
            .catch(() => {});
        }
      }
      sendResponse({ ok: true });
      return;
    }
    if (message.type === "CAPTURE_CURRENT_VIEW") {
      if (manualSession.active) {
        const resp = await chrome.tabs
          .sendMessage(manualSession.tabId, { type: "GET_METRICS" })
          .catch(() => null);
        if (resp?.ok) {
          await enqueueManualTask(() => captureManualFrameInternal(resp.metrics, { force: true }));
        }
      }
      sendResponse({ ok: true });
      return;
    }
    if (message.type === "TOGGLE_MANUAL_AUTO_SCROLL") {
      manualSession.autoOnScroll = Boolean(message.enabled);
      setState({ autoOnScroll: manualSession.autoOnScroll });
      sendResponse({ ok: true });
      return;
    }
    if (message.type === "RESET_CAPTURE") {
      if (manualSession.active) {
        manualSession.paused = false;
        manualSession.frames = [];
        const scrollResp = await chrome.tabs
          .sendMessage(manualSession.tabId, { type: "SCROLL_TO", y: 0, suppressEvent: true })
          .catch(() => null);
        if (scrollResp?.ok) {
          await enqueueManualTask(() => captureManualFrameInternal(scrollResp.metrics, { force: true }));
        }
      }
      sendResponse({ ok: true });
      return;
    }
    if (message.type === "FINISH_MANUAL_CAPTURE") {
      finishManualScrollSession().catch(() => {});
      sendResponse({ ok: true });
      return;
    }
    if (message.type === "PAUSE_CAPTURE") {
      if (manualSession.active) {
        manualSession.paused = true;
        setState({ status: "paused", message: "Manual scroll capture paused. Click Resume to continue." });
        chrome.tabs
          .sendMessage(manualSession.tabId, {
            type: "UPDATE_HUD",
            pct: captureState.progress,
            text: `Paused · ${manualSession.frames.length} views captured`,
            paused: true,
            mode: "manual",
            isAtBottom: Boolean(manualSession.metrics?.isAtBottom),
          })
          .catch(() => {});
      } else {
        controlFlag = "pause";
      }
      sendResponse({ ok: true });
      return;
    }
    if (message.type === "RESUME_CAPTURE") {
      if (manualSession.active) {
        manualSession.paused = false;
        setState({ status: "capturing", message: "Resumed manual scroll capture." });
        chrome.tabs
          .sendMessage(manualSession.tabId, {
            type: "UPDATE_HUD",
            pct: captureState.progress,
            text: `Scroll to capture · ${manualSession.frames.length} views`,
            paused: false,
            mode: "manual",
            isAtBottom: Boolean(manualSession.metrics?.isAtBottom),
          })
          .catch(() => {});
      } else {
        controlFlag = "run";
        setState({ status: "capturing", message: "Resuming scroll capture..." });
      }
      sendResponse({ ok: true });
      return;
    }
    if (message.type === "CANCEL_CAPTURE") {
      if (manualSession.active) {
        const tid = manualSession.tabId;
        manualSession.active = false;
        manualSession.frames = [];
        await chrome.tabs.sendMessage(tid, { type: "STOP_MANUAL_CAPTURE" }).catch(() => {});
        await chrome.tabs.sendMessage(tid, { type: "RESTORE_PAGE" }).catch(() => {});
        setState({ status: "cancelled", message: "Manual scroll capture cancelled." });
      } else {
        controlFlag = "cancel";
      }
      sendResponse({ ok: true });
      return;
    }
    if (message.type === "RESTART_CAPTURE") {
      if (manualSession.active || captureState.mode === "manual") {
        const tid = manualSession.tabId;
        if (tid) {
          manualSession.active = false;
          await chrome.tabs.sendMessage(tid, { type: "STOP_MANUAL_CAPTURE" }).catch(() => {});
          await chrome.tabs.sendMessage(tid, { type: "RESTORE_PAGE" }).catch(() => {});
        }
        await sleep(150);
        runManualScrollSession({ scrollToTop: true }).catch((err) =>
          setState({ status: "failed", error: err?.message || String(err), message: "Reset failed." })
        );
      } else {
        controlFlag = "cancel";
        await sleep(300);
        runFullPageScrollCapture().catch((err) =>
          setState({ status: "failed", error: err?.message || String(err), message: "Restart failed." })
        );
      }
      sendResponse({ ok: true });
      return;
    }
    if (message.type === "TEST_CONNECTION") {
      const data = await pingServer(message.serverUrl, message.apiToken);
      sendResponse({ ok: true, data });
      return;
    }
    if (message.type === "UPLOAD_LAST") {
      const settings = await getSettings();
      const { snapforgeLastCapture } = await chrome.storage.local.get(["snapforgeLastCapture"]);
      if (!snapforgeLastCapture?.dataUrl) throw new Error("No local capture available to upload.");
      const uploaded = await uploadScreenshot(settings.serverUrl, settings.apiToken, {
        image_data: snapforgeLastCapture.dataUrl,
        image_format: "PNG",
        capture_type: snapforgeLastCapture.captureType || "extension",
        source_url: snapforgeLastCapture.sourceUrl || "",
        viewport_preset: "custom",
        viewport_width: snapforgeLastCapture.width || 1440,
        viewport_height: snapforgeLastCapture.height || 900,
        filename: (snapforgeLastCapture.title || "extension-capture").slice(0, 60),
      });
      snapforgeLastCapture.uploaded = uploaded;
      await chrome.storage.local.set({ snapforgeLastCapture });
      setState({ lastCapture: snapforgeLastCapture, message: "Synced to SnapForge Studio!" });
      sendResponse({ ok: true, uploaded });
      return;
    }
    sendResponse({ ok: false, error: "Unknown command." });
  })().catch((err) => {
    sendResponse({ ok: false, error: err?.message || String(err) });
  });
  return true;
});
