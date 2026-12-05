/**
 * Capture modes controller:
 * Mode 1: Full Webpage & Auto-Scroll Capture via Playwright API + polling
 * Mode 2: Computer Screen / Window / Tab Capture via getDisplayMedia
 * Mode 3: Selected Area Capture (URL render, Workspace DOM snapshot, Preview crop, Screen grab, Local file)
 */

import { apiFetch, showToast } from "./api.js";
import { openAreaSelector } from "./area_selector.js";

export class CaptureController {
  constructor({ onScreenshotCreated, getActiveScreenshot }) {
    this.onScreenshotCreated = onScreenshotCreated;
    this.getActiveScreenshot = getActiveScreenshot;
    this.activeJobId = null;
    this.pollTimer = null;
    this.selectedPreset = "desktop";
    this.init();
  }

  init() {
    this.checkScreenCaptureSupport();
    this.bindFullPageEvents();
    this.bindScreenCaptureEvents();
    this.bindAreaCaptureEvents();
  }

  showScreenUnsupportedGuide(reasonText) {
    const notice = document.getElementById("screenSupportNotice");
    const textEl = document.getElementById("screenSupportText");
    const actionsEl = document.getElementById("screenSupportActions");
    if (!notice || !textEl) return;

    textEl.textContent = reasonText;
    notice.className = "notice-box warning";
    notice.classList.remove("hidden");
    actionsEl?.classList.remove("hidden");
  }

  checkScreenCaptureSupport() {
    const btnScreen = document.getElementById("btnScreenCapture");
    const btnAreaScreen = document.getElementById("btnAreaFromScreen");

    document.getElementById("btnCopyLocalUrl")?.addEventListener("click", async () => {
      const targetUrl = window.location.origin.replace("127.0.0.1", "localhost");
      try {
        await navigator.clipboard.writeText(targetUrl);
        showToast(`Copied ${targetUrl} — open it in Chrome or Edge for desktop screen capture.`, "success");
      } catch (_) {
        showToast(`Open ${targetUrl} in Chrome or Edge to use OS screen sharing.`, "info");
      }
    });

    if (!window.isSecureContext) {
      this.showScreenUnsupportedGuide(
        "Screen Capture requires a secure context (https:// or http://localhost). Open SnapForge over localhost or HTTPS."
      );
      return;
    }
    if (!navigator.mediaDevices || typeof navigator.mediaDevices.getDisplayMedia !== "function") {
      this.showScreenUnsupportedGuide(
        "This browser does not expose navigator.mediaDevices.getDisplayMedia. Open http://localhost:8000 in desktop Chrome, Edge, or Firefox."
      );
      if (btnScreen) btnScreen.disabled = true;
      if (btnAreaScreen) btnAreaScreen.disabled = true;
    }
  }

  bindFullPageEvents() {
    document.querySelectorAll("#viewportPresetGroup .pill-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        document.querySelectorAll("#viewportPresetGroup .pill-btn").forEach((b) => b.classList.remove("active"));
        btn.classList.add("active");
        this.selectedPreset = btn.dataset.preset;
        document.getElementById("customViewportRow").classList.toggle("hidden", this.selectedPreset !== "custom");
      });
    });

    document.getElementById("btnToggleAdvanced").addEventListener("click", () => {
      document.getElementById("advancedOptionsDrawer").classList.toggle("hidden");
    });

    document.getElementById("urlInput").addEventListener("input", (e) => {
      const areaUrl = document.getElementById("areaUrlInput");
      if (areaUrl && !areaUrl.dataset.userEdited) {
        areaUrl.value = e.target.value;
      }
    });

    document.getElementById("fullPageCaptureForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      await this.startUrlCapture();
    });

    document.getElementById("btnStartManualScroll")?.addEventListener("click", async () => {
      await this.startManualScrollSession();
    });

    document.getElementById("btnJobPauseResume").addEventListener("click", async () => {
      if (!this.activeJobId) return;
      const isPaused = document.getElementById("btnJobPauseResume").dataset.paused === "1";
      const action = isPaused ? "resume" : "pause";
      try {
        const job = await apiFetch(`/api/captures/${this.activeJobId}/${action}/`, { method: "POST" });
        this.renderJobState(job);
      } catch (err) {
        showToast(err.message, "error");
      }
    });

    document.getElementById("btnJobCancel").addEventListener("click", async () => {
      if (!this.activeJobId) return;
      try {
        const job = await apiFetch(`/api/captures/${this.activeJobId}/cancel/`, { method: "POST" });
        this.renderJobState(job);
      } catch (err) {
        showToast(err.message, "error");
      }
    });

    document.getElementById("btnJobRestart").addEventListener("click", async () => {
      if (!this.activeJobId) return;
      try {
        const newJob = await apiFetch(`/api/captures/${this.activeJobId}/restart/`, { method: "POST" });
        this.beginPolling(newJob);
      } catch (err) {
        showToast(err.message, "error");
      }
    });

    document.getElementById("btnJobRetry").addEventListener("click", async () => {
      try {
        if (this.activeJobId) {
          const newJob = await apiFetch(`/api/captures/${this.activeJobId}/restart/`, { method: "POST" });
          this.beginPolling(newJob);
        } else {
          await this.startUrlCapture();
        }
      } catch (err) {
        showToast(err?.message || "Failed to retry capture.", "error");
      }
    });
  }

  async startUrlCapture() {
    const rawUrl = document.getElementById("urlInput").value.trim();
    if (!rawUrl) {
      showToast("Please enter a website URL.", "warning");
      return;
    }

    const payload = {
      target_url: rawUrl,
      capture_mode: document.getElementById("urlCaptureEngine").value,
      viewport_preset: this.selectedPreset,
      image_format: document.getElementById("urlCaptureFormat").value,
      hide_sticky_headers: document.getElementById("optHideSticky").checked,
      wait_for_lazy_images: document.getElementById("optLazyImages").checked,
      max_scroll_px: Number(document.getElementById("optMaxScroll").value) || 120000,
      max_duration_sec: Number(document.getElementById("optMaxDuration").value) || 180,
      scroll_delay_ms: Number(document.getElementById("optScrollDelay").value) || 350,
    };

    const force2x = document.getElementById("optDeviceScale2x")?.checked;
    if (force2x || payload.capture_mode === "paginated_scroll" || this.selectedPreset === "desktop_fhd") {
      payload.device_scale_factor = 2;
    }

    if (this.selectedPreset === "custom") {
      payload.viewport_width = Number(document.getElementById("customVpWidth").value) || 1440;
      payload.viewport_height = Number(document.getElementById("customVpHeight").value) || 900;
    }

    const btn = document.getElementById("btnStartUrlCapture");
    btn.disabled = true;
    btn.textContent = "Starting...";
    try {
      const job = await apiFetch("/api/captures/start/", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      this.beginPolling(job);
    } catch (err) {
      showToast(err.message, "error");
    } finally {
      btn.disabled = false;
      btn.textContent = "Capture Full Page";
    }
  }

  async startManualScrollSession() {
    const rawUrl = document.getElementById("urlInput").value.trim();
    if (!rawUrl) {
      showToast("Please enter a website URL first to start Manual Scroll & Drag Capture.", "warning");
      document.getElementById("urlInput").focus();
      return;
    }

    const startBtn = document.getElementById("btnStartManualScroll");
    if (startBtn) {
      startBtn.disabled = true;
      startBtn.textContent = "Opening Live Browser...";
    }

    const payload = {
      target_url: rawUrl,
      viewport_preset: this.selectedPreset,
      hide_sticky_headers: document.getElementById("optHideSticky")?.checked ?? true,
      wait_for_lazy_images: document.getElementById("optLazyImages")?.checked ?? true,
    };
    if (document.getElementById("optDeviceScale2x")?.checked || this.selectedPreset === "desktop_fhd") {
      payload.device_scale_factor = 2;
    }
    if (this.selectedPreset === "custom") {
      payload.viewport_width = Number(document.getElementById("customVpWidth").value) || 1440;
      payload.viewport_height = Number(document.getElementById("customVpHeight").value) || 900;
    }

    let state = null;
    try {
      state = await apiFetch("/api/captures/manual/start/", {
        method: "POST",
        body: JSON.stringify(payload),
      });
    } catch (err) {
      showToast(err.message || "Could not start manual scroll session.", "error");
      return;
    } finally {
      if (startBtn) {
        startBtn.disabled = false;
        startBtn.textContent = "Start Scrolling Capture (Manual)";
      }
    }

    this.bindInteractiveManualModal(state);
  }

  bindInteractiveManualModal(initialState) {
    const modal = document.getElementById("manualScrollModal");
    const stage = document.getElementById("manualScrollStage");
    const spacer = document.getElementById("manualScrollSpacer");
    const imgEl = document.getElementById("manualLiveFrameImg");
    const statusPill = document.getElementById("manualStatusPill");
    const targetChip = document.getElementById("manualScrollTargetChip");
    const posChip = document.getElementById("manualScrollPosChip");
    const vpChip = document.getElementById("manualViewportChip");
    const tilesChip = document.getElementById("manualTilesCountChip");
    const bottomBadge = document.getElementById("manualBottomBadge");
    const chkAuto = document.getElementById("chkManualAutoScroll");

    const btnStart = document.getElementById("btnManualStart");
    const btnCapView = document.getElementById("btnManualCaptureView");
    const btnPause = document.getElementById("btnManualPause");
    const btnResume = document.getElementById("btnManualResume");
    const btnReset = document.getElementById("btnManualReset");
    const btnFinish = document.getElementById("btnManualFinish");
    const btnCancel = document.getElementById("btnManualCancel");
    const btnPageDn = document.getElementById("btnManualPageDown");
    const btnBottom = document.getElementById("btnManualJumpBottom");

    let curState = initialState;
    let suppressScroll = false;
    let scrollDebounce = null;
    let busy = false;
    let closed = false;

    const getScale = () => {
      const stageH = Math.max(240, stage.clientHeight - 24);
      const vpH = Math.max(100, curState.client_height || 900);
      return stageH / vpH;
    };

    const renderState = (st) => {
      curState = st;
      if (st.preview_data) {
        imgEl.src = st.preview_data;
      }
      const isPaused = st.status === "paused";
      statusPill.textContent = isPaused ? "PAUSED" : st.is_at_bottom ? "BOTTOM REACHED" : "CAPTURING";
      statusPill.className = isPaused ? "status-pill paused" : "status-pill";
      btnPause.classList.toggle("hidden", isPaused);
      btnResume.classList.toggle("hidden", !isPaused);

      targetChip.textContent = st.scroll_mode === "element" ? "Internal Scroll Container" : "Window Scroll";
      posChip.textContent = `Scroll Y: ${st.scroll_y} / ${st.max_scroll_y} px (Total ${st.scroll_height} px)`;
      vpChip.textContent = `${st.viewport_width} × ${st.viewport_height}`;
      tilesChip.textContent = `Captured Views: ${st.tiles_count}`;
      bottomBadge.classList.toggle("hidden", !st.is_at_bottom);

      const scale = getScale();
      const targetSpacerH = Math.max(stage.clientHeight, Math.round((st.scroll_height || 900) * scale));
      spacer.style.height = `${targetSpacerH}px`;

      // Sync phantom scrollbar thumb safely without recursive trigger
      const desiredTop = Math.round((st.scroll_y || 0) * scale);
      if (Math.abs(stage.scrollTop - desiredTop) > 12) {
        suppressScroll = true;
        stage.scrollTop = desiredTop;
        setTimeout(() => {
          suppressScroll = false;
        }, 50);
      }
    };

    const syncScrollToServer = async (targetDocY) => {
      if (closed || busy) return;
      busy = true;
      try {
        const autoCapture = Boolean(chkAuto?.checked) && curState.status !== "paused";
        const updated = await apiFetch(`/api/captures/manual/${curState.session_id}/scroll/`, {
          method: "POST",
          body: JSON.stringify({ scroll_y: Math.max(0, Math.round(targetDocY)), auto_capture: autoCapture }),
        });
        renderState(updated);
      } catch (err) {
        showToast(err.message, "error");
      } finally {
        busy = false;
      }
    };

    const onStageScroll = () => {
      if (suppressScroll || closed) return;
      clearTimeout(scrollDebounce);
      scrollDebounce = setTimeout(() => {
        const scale = getScale();
        const maxStage = Math.max(1, stage.scrollHeight - stage.clientHeight);
        const targetY =
          stage.scrollTop >= maxStage - 4
            ? curState.max_scroll_y
            : Math.round(stage.scrollTop / Math.max(0.05, scale));
        syncScrollToServer(targetY);
      }, 140);
    };

    const cleanup = () => {
      closed = true;
      clearTimeout(scrollDebounce);
      modal.classList.add("hidden");
      stage.removeEventListener("scroll", onStageScroll);
      btnStart.removeEventListener("click", onStartFresh);
      btnCapView.removeEventListener("click", onCaptureView);
      btnPause.removeEventListener("click", onPause);
      btnResume.removeEventListener("click", onResume);
      btnReset.removeEventListener("click", onReset);
      btnFinish.removeEventListener("click", onFinish);
      btnCancel.removeEventListener("click", onCancel);
      btnPageDn.removeEventListener("click", onPageDown);
      btnBottom.removeEventListener("click", onJumpBottom);
      this._manualCleanup = null;
    };

    const onStartFresh = async () => {
      await onReset();
      showToast("Started fresh manual scroll capture at top of page.", "success");
    };

    const onCaptureView = async () => {
      if (closed || busy) return;
      busy = true;
      try {
        const updated = await apiFetch(`/api/captures/manual/${curState.session_id}/capture-view/`, {
          method: "POST",
        });
        renderState(updated);
        showToast(`Captured view at y=${updated.scroll_y}px (${updated.tiles_count} total views).`, "success");
      } catch (err) {
        showToast(err.message, "error");
      } finally {
        busy = false;
      }
    };

    const sendCtrl = async (action) => {
      const updated = await apiFetch(`/api/captures/manual/${curState.session_id}/control/`, {
        method: "POST",
        body: JSON.stringify({ action }),
      });
      return updated;
    };

    const onPause = async () => {
      try {
        renderState(await sendCtrl("pause"));
        showToast("Manual scroll capture paused.", "info");
      } catch (err) {
        showToast(err.message, "error");
      }
    };

    const onResume = async () => {
      try {
        renderState(await sendCtrl("resume"));
        showToast("Manual scroll capture resumed.", "success");
      } catch (err) {
        showToast(err.message, "error");
      }
    };

    const onReset = async () => {
      try {
        suppressScroll = true;
        stage.scrollTop = 0;
        const st = await sendCtrl("reset");
        renderState(st);
        suppressScroll = false;
        showToast("Reset capture to top of page (1 view).", "info");
      } catch (err) {
        suppressScroll = false;
        showToast(err.message, "error");
      }
    };

    const onFinish = async () => {
      if (closed) return;
      btnFinish.disabled = true;
      btnFinish.textContent = "Stitching...";
      try {
        const fmt = document.getElementById("urlCaptureFormat")?.value || "PNG";
        const ss = await apiFetch(`/api/captures/manual/${curState.session_id}/finish/`, {
          method: "POST",
          body: JSON.stringify({ image_format: fmt, quality: 92 }),
        });
        cleanup();
        this.onScreenshotCreated(ss);
        showToast(`Stitched manual scroll capture (${ss.width} × ${ss.height} px)!`, "success");
      } catch (err) {
        btnFinish.disabled = false;
        btnFinish.textContent = "Finish Capture";
        showToast(err.message, "error");
      }
    };

    const onCancel = async () => {
      try {
        await sendCtrl("cancel");
      } catch (_) {}
      cleanup();
      showToast("Manual scroll capture cancelled.", "info");
    };

    const onPageDown = () => {
      const step = Math.round((curState.client_height || 900) * 0.85);
      syncScrollToServer(Math.min(curState.max_scroll_y || 0, (curState.scroll_y || 0) + step));
    };

    const onJumpBottom = () => {
      syncScrollToServer(curState.max_scroll_y || curState.scroll_height || 999999);
    };

    this._manualCleanup = onCancel;
    modal.classList.remove("hidden");
    btnFinish.disabled = false;
    btnFinish.textContent = "Finish Capture";
    renderState(initialState);
    stage.focus();

    stage.addEventListener("scroll", onStageScroll);
    btnStart.addEventListener("click", onStartFresh);
    btnCapView.addEventListener("click", onCaptureView);
    btnPause.addEventListener("click", onPause);
    btnResume.addEventListener("click", onResume);
    btnReset.addEventListener("click", onReset);
    btnFinish.addEventListener("click", onFinish);
    btnCancel.addEventListener("click", onCancel);
    btnPageDn.addEventListener("click", onPageDown);
    btnBottom.addEventListener("click", onJumpBottom);
  }

  beginPolling(job) {
    if (this.pollTimer) clearInterval(this.pollTimer);
    this.activeJobId = job.id;
    document.getElementById("captureProgressPanel").classList.remove("hidden");
    this.renderJobState(job);
    let consecutivePollErrors = 0;

    this.pollTimer = setInterval(async () => {
      try {
        const updated = await apiFetch(`/api/captures/${this.activeJobId}/status/`);
        consecutivePollErrors = 0;
        this.renderJobState(updated);
        if (["completed", "partial", "cancelled", "failed"].includes(updated.status)) {
          clearInterval(this.pollTimer);
          this.pollTimer = null;
          if (updated.screenshot) {
            this.onScreenshotCreated(updated.screenshot);
          }
          if (updated.status === "completed") {
            showToast("Full webpage screenshot captured!", "success");
          } else if (updated.status === "partial") {
            showToast(`Partial screenshot saved: ${updated.partial_reason}`, "warning");
          } else if (updated.status === "failed") {
            showToast(updated.error_message || "Capture failed.", "error");
          }
        }
      } catch (err) {
        consecutivePollErrors += 1;
        if (consecutivePollErrors < 3) return;
        clearInterval(this.pollTimer);
        this.pollTimer = null;
        document.getElementById("btnJobRetry")?.classList.remove("hidden");
        showToast(err?.message || "Lost connection while polling capture status. Click Retry.", "error");
      }
    }, 600);
  }

  renderJobState(job) {
    const pill = document.getElementById("jobStatusPill");
    const msg = document.getElementById("jobStatusMessage");
    const fill = document.getElementById("jobProgressFill");
    const errBox = document.getElementById("jobErrorBanner");
    const pauseBtn = document.getElementById("btnJobPauseResume");
    const cancelBtn = document.getElementById("btnJobCancel");
    const retryBtn = document.getElementById("btnJobRetry");

    pill.textContent = job.status.toUpperCase();
    pill.className = `status-pill ${job.status}`;
    msg.textContent = job.status_message || job.status;
    fill.style.width = `${job.progress_percent || 0}%`;

    document.getElementById("metricPct").textContent = `${job.progress_percent || 0}%`;
    document.getElementById("metricScrollY").textContent = `${job.current_scroll_y || 0} px`;
    document.getElementById("metricHeight").textContent = `${job.captured_height || 0} / ${job.total_page_height || 0} px`;
    const pagesCount = job.total_pages || job.tiles_captured || 0;
    document.getElementById("metricTiles").textContent = job.current_page ? `Page ${job.current_page} (${pagesCount} total)` : String(pagesCount);
    const folderEl = document.getElementById("metricFolder");
    if (folderEl) folderEl.textContent = job.capture_folder ? `Screenshots/${job.capture_folder}` : "Allocating...";

    const terminal = ["completed", "partial", "cancelled", "failed"].includes(job.status);
    pauseBtn.disabled = terminal;
    cancelBtn.disabled = terminal;
    pauseBtn.dataset.paused = job.status === "paused" ? "1" : "0";
    pauseBtn.textContent = job.status === "paused" ? "Resume" : "Pause";
    retryBtn.classList.toggle("hidden", job.status !== "failed");

    if (job.status === "failed" && job.error_message) {
      errBox.textContent = job.error_message;
      errBox.classList.remove("hidden");
    } else {
      errBox.classList.add("hidden");
    }
  }

  async cancelActiveCapture() {
    if (!this.activeJobId) return;
    try {
      const job = await apiFetch(`/api/captures/${this.activeJobId}/cancel/`, { method: "POST" });
      this.renderJobState(job);
    } catch (_) {}
  }

  async grabDisplayFrame(surfaceHint = "any") {
    if (!navigator.mediaDevices?.getDisplayMedia) {
      const err = new Error("Screen Capture API (getDisplayMedia) is not available in this browser.");
      err.name = "NotSupportedError";
      throw err;
    }

    const videoConstraints =
      surfaceHint !== "any" ? { displaySurface: surfaceHint } : true;

    let stream = null;
    try {
      stream = await navigator.mediaDevices.getDisplayMedia({
        video: videoConstraints,
        audio: false,
      });

      const video = document.createElement("video");
      video.srcObject = stream;
      video.muted = true;
      await video.play();

      await new Promise((resolve) => {
        if (video.videoWidth > 0 && video.readyState >= 2) {
          requestAnimationFrame(() => resolve());
          return;
        }
        video.onloadeddata = () => requestAnimationFrame(() => resolve());
      });

      const canvas = document.createElement("canvas");
      canvas.width = video.videoWidth || 1280;
      canvas.height = video.videoHeight || 720;
      canvas.getContext("2d").drawImage(video, 0, 0, canvas.width, canvas.height);
      return canvas;
    } finally {
      if (stream) {
        stream.getTracks().forEach((track) => track.stop());
      }
    }
  }

  handleDisplayMediaError(err, sourceContext = "screen") {
    const msg = String(err?.message || "").toLowerCase();
    if (err?.name === "NotAllowedError" || err?.name === "AbortError") {
      showToast("Screen sharing permission was cancelled or denied by the user.", "warning");
      return;
    }
    if (err?.name === "NotSupportedError" || msg.includes("not supported") || msg.includes("not available")) {
      const detail =
        "Your current embedded IDE browser pane does not have a desktop Screen/Window picker. Click the Open-in-Browser icon (↗) at the top-right or open http://127.0.0.1:8000 in Google Chrome or Microsoft Edge to capture any Screen, Application Window, or Tab.";
      this.showScreenUnsupportedGuide(detail);
      if (sourceContext === "area") {
        const areaNote = document.getElementById("areaSupportNotice");
        if (areaNote) {
          areaNote.textContent =
            "Screen/Window picker requires desktop Chrome or Edge (click ↗ at top-right or open http://127.0.0.1:8000 in Chrome). Inside this embedded pane, use 'Select on URL', 'Select Area on Current Workspace', or 'Load Local Image'.";
          areaNote.classList.remove("hidden");
        }
      }
      showToast(detail, "warning");
      return;
    }
    showToast(err?.message || "Failed to capture screen.", "error");
  }

  /**
   * Render the current visible same-origin workspace page to an HTML5 Canvas
   * using SVG foreignObject serialization with inlined CSS styles.
   */
  async captureCurrentWorkspaceToCanvas() {
    const w = window.innerWidth;
    const h = window.innerHeight;
    const theme = document.documentElement.getAttribute("data-theme") || "dark";
    const bgColor = getComputedStyle(document.body).backgroundColor || (theme === "light" ? "#f6f8fb" : "#090b10");

    // Collect all same-origin CSS rules cleanly
    let cssText = "";
    for (const sheet of Array.from(document.styleSheets)) {
      try {
        const rules = Array.from(sheet.cssRules || []);
        cssText += rules.map((r) => r.cssText).join("\n") + "\n";
      } catch (_) {}
    }

    const clone = document.documentElement.cloneNode(true);
    // Remove modals/toasts/scripts from snapshot clone
    clone.querySelectorAll("script, #toastContainer, #areaSelectorModal, #editorModal, #confirmModal, #renameModal, #shortcutsModal").forEach((el) => el.remove());

    // Inline same-origin loaded images so SVG foreignObject renders logos and previews cleanly
    const origImgs = document.querySelectorAll("img");
    const cloneImgs = clone.querySelectorAll("img");
    origImgs.forEach((origImg, idx) => {
      const targetImg = cloneImgs[idx];
      if (!targetImg || !origImg.complete || origImg.naturalWidth === 0) return;
      try {
        const ic = document.createElement("canvas");
        ic.width = origImg.naturalWidth;
        ic.height = origImg.naturalHeight;
        ic.getContext("2d").drawImage(origImg, 0, 0);
        targetImg.setAttribute("src", ic.toDataURL("image/png"));
      } catch (_) {}
    });

    // Mirror current input & select values into attributes so serialized HTML shows current typed values
    const origInputs = document.querySelectorAll("input, select, textarea");
    const cloneInputs = clone.querySelectorAll("input, select, textarea");
    origInputs.forEach((orig, idx) => {
      const target = cloneInputs[idx];
      if (!target) return;
      if (orig.type === "checkbox" || orig.type === "radio") {
        if (orig.checked) target.setAttribute("checked", "checked");
        else target.removeAttribute("checked");
      } else if (orig.tagName === "SELECT") {
        Array.from(target.options || []).forEach((opt, oi) => {
          if (oi === orig.selectedIndex) opt.setAttribute("selected", "selected");
          else opt.removeAttribute("selected");
        });
      } else {
        target.setAttribute("value", orig.value);
      }
    });

    const head = clone.querySelector("head");
    if (head) {
      clone.querySelectorAll("link").forEach((l) => l.remove());
      const styleEl = document.createElement("style");
      styleEl.textContent = cssText;
      head.appendChild(styleEl);
    }

    const body = clone.querySelector("body");
    if (body) {
      body.style.width = `${w}px`;
      body.style.height = `${h}px`;
      body.style.overflow = "hidden";
      body.style.background = bgColor;
    }

    const xhtml = new XMLSerializer().serializeToString(clone);
    const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="${w}" height="${h}">
      <foreignObject width="100%" height="100%">${xhtml}</foreignObject>
    </svg>`;

    const url = "data:image/svg+xml;charset=utf-8," + encodeURIComponent(svg);

    const img = await new Promise((resolve, reject) => {
      const im = new Image();
      im.onload = () => resolve(im);
      im.onerror = () => reject(new Error("Could not render workspace snapshot."));
      im.src = url;
    });

    const canvas = document.createElement("canvas");
    canvas.width = w;
    canvas.height = h;
    const ctx = canvas.getContext("2d");
    ctx.fillStyle = bgColor;
    ctx.fillRect(0, 0, w, h);
    ctx.drawImage(img, 0, 0, w, h);
    ctx.getImageData(0, 0, 1, 1);
    return canvas;
  }

  async uploadCanvasOrBlob(blob, { captureType, format = "PNG", width, height, filename = "", sourceUrl = "" }) {
    const fd = new FormData();
    fd.append("image", blob, `${filename || captureType}.${format.toLowerCase() === "jpg" ? "jpg" : "png"}`);
    fd.append("capture_type", captureType);
    fd.append("image_format", format);
    fd.append("viewport_preset", "custom");
    fd.append("viewport_width", String(width || 1440));
    fd.append("viewport_height", String(height || 900));
    if (filename) fd.append("filename", filename);
    if (sourceUrl) fd.append("source_url", sourceUrl);

    return await apiFetch("/api/screenshots/upload/", {
      method: "POST",
      body: fd,
    });
  }

  bindScreenCaptureEvents() {
    document.getElementById("btnScreenCapture").addEventListener("click", async () => {
      const surface = document.getElementById("screenSurfaceSelect").value;
      const fmt = document.getElementById("screenFormatSelect").value;
      try {
        const canvas = await this.grabDisplayFrame(surface);
        const mime = fmt === "JPG" ? "image/jpeg" : "image/png";
        const blob = await new Promise((res) => canvas.toBlob(res, mime, 0.94));
        const saved = await this.uploadCanvasOrBlob(blob, {
          captureType: "computer_screen",
          format: fmt,
          width: canvas.width,
          height: canvas.height,
          filename: `screen-${surface}`,
        });
        this.onScreenshotCreated(saved);
        showToast("Computer screen captured and saved!", "success");
      } catch (err) {
        this.handleDisplayMediaError(err, "screen");
      }
    });

    document.getElementById("btnScrollingWindowCapture")?.addEventListener("click", () => {
      this.startScrollingWindowSession({ openAreaAfter: false });
    });
  }

  /**
   * Live Scrolling Window / Screen Capture:
   * Streams the user-permitted getDisplayMedia window/screen, automatically detects
   * scroll frames as the user scrolls through long native apps (e.g. 112 apps in
   * Windows Settings), optionally floats a Document Picture-in-Picture HUD, and
   * stitches all frames seamlessly on the backend.
   */
  async startScrollingWindowSession({ openAreaAfter = false } = {}) {
    if (!navigator.mediaDevices?.getDisplayMedia) {
      this.handleDisplayMediaError(
        Object.assign(new Error("getDisplayMedia not supported"), { name: "NotSupportedError" }),
        openAreaAfter ? "area" : "screen"
      );
      return;
    }

    const surfaceSel = document.getElementById("screenSurfaceSelect")?.value || "window";
    const videoConstraints = {
      displaySurface: surfaceSel !== "any" ? surfaceSel : "window",
    };

    let stream = null;
    try {
      stream = await navigator.mediaDevices.getDisplayMedia({
        video: videoConstraints,
        audio: false,
      });
    } catch (err) {
      this.handleDisplayMediaError(err, openAreaAfter ? "area" : "screen");
      return;
    }

    const panel = document.getElementById("scrollSessionPanel");
    const badge = document.getElementById("scrollSessBadge");
    const countEl = document.getElementById("scrollSessCount");
    const btnSnap = document.getElementById("btnScrollSnapNow");
    const btnPause = document.getElementById("btnScrollPauseResume");
    const btnResume = document.getElementById("btnScrollResumeBtn");
    const btnReset = document.getElementById("btnScrollReset");
    const btnFinish = document.getElementById("btnScrollFinish");
    const btnCancel = document.getElementById("btnScrollCancel");

    const video = document.createElement("video");
    video.srcObject = stream;
    video.muted = true;
    await video.play();

    await new Promise((resolve) => {
      if (video.videoWidth > 0 && video.readyState >= 2) {
        requestAnimationFrame(() => resolve());
        return;
      }
      video.onloadeddata = () => requestAnimationFrame(() => resolve());
    });

    const fullCanvas = document.createElement("canvas");
    fullCanvas.width = video.videoWidth || 1280;
    fullCanvas.height = video.videoHeight || 720;
    const fullCtx = fullCanvas.getContext("2d");

    // High-resolution enough thumbnail canvas to catch thin text/card changes in dark-mode apps
    const diffW = 480;
    const diffH = 270;
    const diffCanvas = document.createElement("canvas");
    diffCanvas.width = diffW;
    diffCanvas.height = diffH;
    const diffCtx = diffCanvas.getContext("2d", { willReadFrequently: true });

    const frames = [];
    let lastDiffData = null;
    let lastSnapTs = 0;
    let paused = false;
    let ended = false;
    let timerId = null;
    let pipWin = null;
    let pipCountEl = null;

    panel.classList.remove("hidden");
    badge.textContent = "RECORDING SCROLL";
    badge.className = "status-pill";
    btnPause.textContent = "Pause Capture";
    btnPause.classList.remove("hidden");
    btnResume?.classList.add("hidden");
    countEl.textContent = "0";

    const updateCountUI = () => {
      countEl.textContent = String(frames.length);
      if (pipCountEl) pipCountEl.textContent = `${frames.length} frames`;
    };

    const computeChangeStats = (a, b) => {
      if (!a || !b) return { mae: 999, changedFrac: 1 };
      let sum = 0;
      let changed = 0;
      const totalPx = a.length / 4;
      for (let i = 0; i < a.length; i += 4) {
        const d = (Math.abs(a[i] - b[i]) + Math.abs(a[i + 1] - b[i + 1]) + Math.abs(a[i + 2] - b[i + 2])) / 3;
        sum += d;
        if (d > 14) changed++;
      }
      return { mae: sum / totalPx, changedFrac: changed / totalPx };
    };

    const captureCurrentFrame = async (force = false) => {
      if (ended || frames.length >= 250) return;
      if (video.readyState < 2 || video.videoWidth === 0) return;

      diffCtx.drawImage(video, 0, 0, diffW, diffH);
      const currData = diffCtx.getImageData(0, 0, diffW, diffH).data;
      const { mae, changedFrac } = computeChangeStats(currData, lastDiffData);
      const elapsed = Date.now() - lastSnapTs;

      if (!force) {
        // Trigger on crisp text/card movement (>= 1.4% pixels changed) even in dark mode
        if (changedFrac < 0.014 && mae < 1.2) return;
        if (elapsed < 380 && changedFrac < 0.06) return;
      }

      fullCtx.drawImage(video, 0, 0, fullCanvas.width, fullCanvas.height);
      // Capture lossless PNG frames so small text edges stay 100% artifact-free before stitching
      const blob = await new Promise((res) => fullCanvas.toBlob(res, "image/png"));
      if (!blob) return;

      frames.push(blob);
      lastDiffData = new Uint8ClampedArray(currData);
      lastSnapTs = Date.now();
      updateCountUI();
    };

    const cleanupSession = () => {
      ended = true;
      if (timerId) {
        clearInterval(timerId);
        timerId = null;
      }
      stream.getTracks().forEach((t) => t.stop());
      if (pipWin && !pipWin.closed) {
        try {
          pipWin.close();
        } catch (_) {}
      }
      panel.classList.add("hidden");
      btnSnap.removeEventListener("click", onSnapNow);
      btnPause.removeEventListener("click", onTogglePause);
      btnResume?.removeEventListener("click", onTogglePause);
      btnReset?.removeEventListener("click", onResetSession);
      btnFinish.removeEventListener("click", onFinish);
      btnCancel.removeEventListener("click", onCancel);
    };

    const onSnapNow = () => captureCurrentFrame(true);
    const onTogglePause = () => {
      paused = !paused;
      btnPause.classList.toggle("hidden", paused);
      btnResume?.classList.toggle("hidden", !paused);
      badge.textContent = paused ? "PAUSED" : "RECORDING SCROLL";
      badge.className = paused ? "status-pill paused" : "status-pill";
    };
    const onResetSession = async () => {
      frames.length = 0;
      lastDiffData = null;
      lastSnapTs = 0;
      paused = false;
      btnPause.classList.remove("hidden");
      btnResume?.classList.add("hidden");
      badge.textContent = "RECORDING SCROLL";
      badge.className = "status-pill";
      await captureCurrentFrame(true);
      showToast("Reset capture — ready from current frame.", "info");
    };

    const onFinish = async () => {
      if (ended) return;
      await captureCurrentFrame(false);
      const collected = frames.slice();
      cleanupSession();

      if (!collected.length) {
        showToast("No frames were captured.", "warning");
        return;
      }

      const fd = new FormData();
      collected.forEach((b, idx) => fd.append("frames", b, `frame_${idx}.png`));
      const fmt = document.getElementById("screenFormatSelect")?.value || "PNG";
      fd.append("image_format", fmt);
      fd.append("mode", openAreaAfter ? "preview_for_area" : "save");
      fd.append("capture_type", openAreaAfter ? "selected_area" : "computer_screen");
      fd.append("filename", openAreaAfter ? "scrolling-window-area" : "scrolling-window");

      showToast(`Stitching ${collected.length} captured scroll frames...`, "info");
      try {
        const res = await apiFetch("/api/captures/stitch-frames/", {
          method: "POST",
          body: fd,
        });

        if (openAreaAfter) {
          const img = await new Promise((resolve, reject) => {
            const im = new Image();
            im.onload = () => resolve(im);
            im.onerror = () => reject(new Error("Failed to decode stitched scrolling image."));
            im.src = res.image_data;
          });
          if (res.is_partial && res.partial_reason) {
            showToast(res.partial_reason, "warning");
          }
          await this.runAreaSelectionAndSave(img, {
            captureType: "selected_area",
            fullPageCaptureType: "computer_screen",
            filename: "scrolling-window-area",
            fullPageFilename: "scrolling-window",
          });
        } else {
          this.onScreenshotCreated(res);
          if (res.is_partial && res.partial_reason) {
            showToast(`Stitched with notice: ${res.partial_reason}`, "warning");
          } else {
            showToast(`Stitched ${collected.length} scroll frames into ${res.width}×${res.height}px!`, "success");
          }
        }
      } catch (err) {
        showToast(err?.message || "Failed to stitch scrolling frames.", "error");
      }
    };

    const onCancel = () => {
      if (ended) return;
      cleanupSession();
      showToast("Scrolling window capture cancelled.", "info");
    };

    btnSnap.addEventListener("click", onSnapNow);
    btnPause.addEventListener("click", onTogglePause);
    btnResume?.addEventListener("click", onTogglePause);
    btnReset?.addEventListener("click", onResetSession);
    btnFinish.addEventListener("click", onFinish);
    btnCancel.addEventListener("click", onCancel);

    // If user clicks Chrome's native "Stop sharing" floating button, auto-stitch captured frames!
    const videoTrack = stream.getVideoTracks()[0];
    if (videoTrack) {
      videoTrack.addEventListener("ended", () => {
        if (!ended) onFinish();
      });
    }

    // Optional Document Picture-in-Picture mini-HUD floats over native Windows apps in Chrome/Edge 116+
    if (window.documentPictureInPicture?.requestWindow) {
      try {
        pipWin = await window.documentPictureInPicture.requestWindow({ width: 340, height: 165 });
        pipWin.document.body.style.cssText =
          "margin:0;padding:12px;background:#0f172a;color:#f8fafc;font-family:Inter,Segoe UI,sans-serif;display:flex;flex-direction:column;gap:8px;";
        pipWin.document.body.innerHTML = `
          <div style="display:flex;justify-content:space-between;align-items:center;font-size:13px;font-weight:700;">
            <span>SnapForge Scroll Capture</span>
            <span id="pipCount" style="color:#38bdf8;">0 frames</span>
          </div>
          <div style="font-size:11px;color:#cbd5e1;line-height:1.4;">Click inside the target window's app list (away from search boxes) and scroll down steadily.</div>
          <div style="display:flex;gap:8px;margin-top:2px;">
            <button id="pipSnap" style="flex:1;padding:7px;border-radius:7px;border:1px solid #334155;background:#1e293b;color:#fff;cursor:pointer;font-weight:600;">+ Snap</button>
            <button id="pipDone" style="flex:1.5;padding:7px;border-radius:7px;border:0;background:#6366f1;color:#fff;cursor:pointer;font-weight:600;">Finish &amp; Stitch</button>
          </div>
        `;
        pipCountEl = pipWin.document.getElementById("pipCount");
        pipWin.document.getElementById("pipSnap").addEventListener("click", onSnapNow);
        pipWin.document.getElementById("pipDone").addEventListener("click", onFinish);
      } catch (_) {
        pipWin = null;
      }
    }

    // Capture initial top frame immediately and sample every 200ms while scrolling
    await captureCurrentFrame(true);
    timerId = setInterval(() => {
      if (!paused && !ended) {
        captureCurrentFrame(false);
      }
    }, 200);
  }

  async runAreaSelectionAndSave(
    drawable,
    {
      captureType = "selected_area",
      fullPageCaptureType = "",
      filename = "selected-area",
      fullPageFilename = "",
      sourceUrl = "",
      cancelMessage = "",
    } = {}
  ) {
    const selection = await openAreaSelector(drawable);
    if (!selection) {
      if (cancelMessage) showToast(cancelMessage, "info");
      return null;
    }

    const isFull = Boolean(selection.fullPage);
    const saved = await this.uploadCanvasOrBlob(selection.blob, {
      captureType: isFull && fullPageCaptureType ? fullPageCaptureType : captureType,
      format: "PNG",
      width: selection.width,
      height: selection.height,
      filename: isFull && fullPageFilename ? fullPageFilename : filename,
      sourceUrl,
    });
    this.onScreenshotCreated(saved);

    if (selection.copyImmediately) {
      if (selection.copiedDirect) {
        const cw = selection.clipboardWidth || selection.width;
        const ch = selection.clipboardHeight || selection.height;
        const layoutNote = cw !== selection.width ? " (widescreen readable layout for ChatGPT)" : "";
        showToast(
          `Full screenshot (${cw}×${ch} px)${layoutNote} copied directly to clipboard! Paste with Ctrl+V.`,
          "success"
        );
      } else {
        showToast(
          `Full screenshot saved, but direct copy failed: ${selection.copyError || "Permission denied"}.`,
          "warning"
        );
      }
    } else if (isFull) {
      showToast(`Full page (${selection.width}×${selection.height}) saved!`, "success");
    } else {
      showToast(`Selected area (${selection.width}×${selection.height}) saved!`, "success");
    }
    return saved;
  }

  bindAreaCaptureEvents() {
    const areaUrlInput = document.getElementById("areaUrlInput");
    areaUrlInput.addEventListener("input", () => {
      areaUrlInput.dataset.userEdited = areaUrlInput.value.trim() ? "1" : "";
    });

    // 1. Mode 3 via Website URL (Playwright render -> Interactive Area Selector)
    document.getElementById("btnAreaFromUrl").addEventListener("click", async () => {
      const targetUrl = (areaUrlInput.value || document.getElementById("urlInput").value).trim();
      if (!targetUrl) {
        showToast("Enter a website URL to capture and select an area.", "warning");
        areaUrlInput.focus();
        return;
      }

      const btn = document.getElementById("btnAreaFromUrl");
      btn.disabled = true;
      btn.textContent = "Loading...";
      try {
        const data = await apiFetch("/api/captures/area-preview/", {
          method: "POST",
          body: JSON.stringify({
            target_url: targetUrl,
            viewport_width: 1440,
            viewport_height: 900,
          }),
        });
        const img = await new Promise((resolve, reject) => {
          const im = new Image();
          im.onload = () => resolve(im);
          im.onerror = () => reject(new Error("Failed to decode webpage preview."));
          im.src = data.image_data;
        });

        await this.runAreaSelectionAndSave(img, {
          captureType: "selected_area",
          fullPageCaptureType: "full_page",
          filename: "webpage-area",
          fullPageFilename: "webpage-full",
          sourceUrl: data.source_url,
          cancelMessage: "Area selection cancelled.",
        });
      } catch (err) {
        showToast(err?.message || "Could not load webpage for area selection.", "error");
      } finally {
        btn.disabled = false;
        btn.textContent = "Select on URL";
      }
    });

    // 2. Mode 3 on Current Workspace Page (works everywhere without getDisplayMedia)
    document.getElementById("btnAreaCurrentPage").addEventListener("click", async () => {
      try {
        const canvas = await this.captureCurrentWorkspaceToCanvas();
        await this.runAreaSelectionAndSave(canvas, {
          captureType: "selected_area",
          filename: "workspace-area",
          cancelMessage: "Area selection cancelled.",
        });
      } catch (err) {
        showToast(err?.message || "Could not capture current workspace.", "error");
      }
    });

    // 3. Mode 3 from OS Screen / Window (getDisplayMedia)
    document.getElementById("btnAreaFromScreen").addEventListener("click", async () => {
      try {
        const frameCanvas = await this.grabDisplayFrame("any");
        await this.runAreaSelectionAndSave(frameCanvas, {
          captureType: "selected_area",
          fullPageCaptureType: "computer_screen",
          filename: "screen-area",
          fullPageFilename: "screen-capture",
          cancelMessage: "Area selection cancelled.",
        });
      } catch (err) {
        this.handleDisplayMediaError(err, "area");
      }
    });

    // 3b. Mode 3 Scrolling Window -> Select Area across full stitched scroll
    document.getElementById("btnScrollingAreaCapture")?.addEventListener("click", () => {
      this.startScrollingWindowSession({ openAreaAfter: true });
    });

    // 4. Mode 3 on Current Preview
    document.getElementById("btnAreaFromPreview").addEventListener("click", async () => {
      const active = this.getActiveScreenshot();
      if (!active?.image_url) {
        showToast("Capture a webpage first or use 'Select on URL' / 'Select Area on Current Workspace'.", "warning");
        return;
      }
      const img = new Image();
      img.crossOrigin = "anonymous";
      img.onload = async () => {
        await this.runAreaSelectionAndSave(img, {
          captureType: "selected_area",
          filename: `${active.filename.replace(/\.[^.]+$/, "")}-area`,
          fullPageFilename: active.filename.replace(/\.[^.]+$/, ""),
        });
      };
      img.onerror = () => showToast("Failed to load preview image for area selection.", "error");
      img.src = active.image_url;
    });

    // 5. Mode 3 from Local Image Upload
    document.getElementById("areaLocalFileInput").addEventListener("change", (e) => {
      const file = e.target.files?.[0];
      e.target.value = "";
      if (!file) return;
      const url = URL.createObjectURL(file);
      const img = new Image();
      img.onload = async () => {
        URL.revokeObjectURL(url);
        await this.runAreaSelectionAndSave(img, {
          captureType: "selected_area",
          filename: file.name.replace(/\.[^.]+$/, "") + "-area",
          fullPageFilename: file.name.replace(/\.[^.]+$/, ""),
        });
      };
      img.onerror = () => {
        URL.revokeObjectURL(url);
        showToast("Unsupported or invalid image file.", "error");
      };
      img.src = url;
    });
  }
}
