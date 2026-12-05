/**
 * SnapForge Studio Main Application Entrypoint.
 */

import {
  apiFetch,
  confirmAction,
  copyAllPagesRichHtmlToClipboard,
  copyScreenshotToClipboard,
  copyVisibleRegionToClipboard,
  downloadScreenshotFile,
  formatBytes,
  saveAllCrispPngsDirectly,
  showToast,
} from "./api.js";
import { CaptureController } from "./capture.js";
import { ScreenshotEditor } from "./editor.js";
import { HistoryManager } from "./history.js";
import { SmartImageViewer } from "./smart_viewer.js";

class SnapForgeApp {
  constructor() {
    const rawBootstrap = document.getElementById("appBootstrapData")?.textContent || "{}";
    this.bootstrap = JSON.parse(rawBootstrap);
    this.activeScreenshot = null;
    this.zoomMode = "fit"; // 'fit' | numeric scale factor (0.15 .. 4.0)
    this.zoomScale = 1.0;
    this.claritySettings = { sharpness: 0, contrast: 0, brightness: 0, denoise: 0 };

    this.previewViewer = new SmartImageViewer({
      viewportEl: document.getElementById("previewViewport"),
      backingImgEl: document.getElementById("previewImage"),
      readoutEl: document.getElementById("zoomReadout"),
      scaleInfoEl: document.getElementById("previewScaleChip"),
      onStateChange: ({ zoomMode, zoomScale }) => {
        this.zoomMode = zoomMode;
        this.zoomScale = zoomScale;
      },
    });
    this.readerViewer = new SmartImageViewer({
      viewportEl: document.getElementById("readerScrollStage"),
      backingImgEl: document.getElementById("readerImage"),
      readoutEl: document.getElementById("readerZoomReadout"),
    });
    this.copyPagesState = {
      screenshot: null,
      layout: "sheets",
      pages: [],
      sheets: [],
      copiedSet: new Set(),
      nextItem: 1,
    };

    this.editor = new ScreenshotEditor({
      onSaved: (saved) => {
        this.setActiveScreenshot(saved);
        this.history.load(1);
      },
    });

    this.history = new HistoryManager({
      onOpenPreview: (item) => {
        this.setActiveScreenshot(item);
        this.switchSection("capture");
      },
      onOpenEditor: (item) => {
        this.setActiveScreenshot(item);
        this.editor.open(item);
      },
      onCopy: (item) => {
        this.handleCopyScreenshot(item);
      },
      onDeleted: (deletedId) => {
        if (this.activeScreenshot?.id === deletedId) {
          this.clearActiveScreenshot();
        }
      },
      onUpdateCount: (count) => {
        document.getElementById("historyCountBadge").textContent = String(count);
      },
    });

    this.capture = new CaptureController({
      onScreenshotCreated: (screenshot) => {
        this.setActiveScreenshot(screenshot);
        this.history.load(1);
      },
      getActiveScreenshot: () => this.activeScreenshot,
    });

    this.init();
  }

  async init() {
    this.bindNavigation();
    this.bindOnboardingAndNetworkBanner();
    this.bindPreviewActions();
    this.bindSettingsAndExtension();
    this.bindKeyboardShortcuts();
    this.applyPreferencesToUI(this.bootstrap.preferences || {});

    const items = await this.history.load(1);

    // Check deep link ?screenshot=<uuid> (e.g. opened from Chrome Extension)
    const params = new URLSearchParams(window.location.search);
    const targetId = params.get("screenshot");
    if (targetId) {
      try {
        const fetched = await apiFetch(`/api/screenshots/${targetId}/`);
        this.setActiveScreenshot(fetched);
      } catch (_) {
        if (items.length) this.setActiveScreenshot(items[0]);
      }
    } else if (items.length) {
      this.setActiveScreenshot(items[0]);
    }
  }

  switchSection(sectionName) {
    document.querySelectorAll(".app-section").forEach((sec) => {
      sec.classList.toggle("hidden", sec.id !== `section-${sectionName}`);
    });
    document.querySelectorAll(".nav-item[data-section]").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.section === sectionName);
    });

    const titleMap = {
      capture: "Capture Studio",
      history: "Screenshot History",
      compare: "Compare Screenshots",
      extension: "Chrome Extension",
      settings: "Workspace Settings",
    };
    document.getElementById("topbarTitle").textContent = titleMap[sectionName] || "SnapForge Studio";
    document.getElementById("appSidebar").classList.remove("open");

    if (sectionName === "history" || sectionName === "compare") {
      this.history.load(this.history.currentPage);
    }
  }

  bindOnboardingAndNetworkBanner() {
    const onboarding = document.getElementById("onboardingCard");
    if (onboarding) {
      try {
        if (window.localStorage.getItem("snapforge_onboarding_dismissed") === "1") {
          onboarding.classList.add("hidden");
        }
      } catch (_) {}
      document.getElementById("btnDismissOnboarding")?.addEventListener("click", () => {
        onboarding.classList.add("hidden");
        try {
          window.localStorage.setItem("snapforge_onboarding_dismissed", "1");
        } catch (_) {}
      });
    }

    const netBanner = document.getElementById("networkStatusBanner");
    const syncOnline = () => {
      if (!netBanner) return;
      const offline = typeof navigator !== "undefined" && navigator.onLine === false;
      netBanner.classList.toggle("hidden", !offline);
    };
    syncOnline();
    window.addEventListener("offline", syncOnline);
    window.addEventListener("online", () => {
      syncOnline();
      showToast("Network connection restored.", "success");
    });
  }

  bindNavigation() {
    document.querySelectorAll(".nav-item[data-section]").forEach((btn) => {
      btn.addEventListener("click", () => this.switchSection(btn.dataset.section));
    });

    document.getElementById("mobileMenuBtn").addEventListener("click", () => {
      document.getElementById("appSidebar").classList.toggle("open");
    });
  }

  setActiveScreenshot(ss) {
    this.activeScreenshot = ss;
    this.previewGridMode = false;
    document.getElementById("previewEmptyState").classList.add("hidden");
    document.getElementById("previewActiveWrap").classList.remove("hidden");

    document.getElementById("previewTitle").textContent = ss.filename;
    document.getElementById("previewDimsChip").textContent = `${ss.width} × ${ss.height} px`;
    document.getElementById("previewSizeChip").textContent = formatBytes(ss.file_size);
    document.getElementById("previewFormatChip").textContent = ss.image_format;
    document.getElementById("previewTypeChip").textContent = ss.capture_type_display || ss.capture_type;

    const baseName = (ss.filename || "screenshot").replace(/\.[^.]+$/, "");
    document.getElementById("exportFilenameInput").value = baseName;

    const partialBanner = document.getElementById("previewPartialBanner");
    if (ss.is_partial && ss.partial_reason) {
      partialBanner.textContent = `Partial / Truncated Capture: ${ss.partial_reason}`;
      partialBanner.classList.remove("hidden");
    } else {
      partialBanner.classList.add("hidden");
    }

    const totalPagesMeta = Number(ss.metadata?.total_pages || 0);
    const folderChip = document.getElementById("previewFolderChip");
    if (folderChip) {
      if (ss.capture_folder) {
        folderChip.textContent = `Screenshots/${ss.capture_folder} · ${totalPagesMeta || 1} page(s)`;
        folderChip.classList.remove("hidden");
      } else {
        folderChip.classList.add("hidden");
      }
    }

    const isMultiPage =
      ss.height > ss.width * 2.5 || totalPagesMeta > 1 || ss.capture_type === "paginated_scroll";
    const tallBanner = document.getElementById("tallReadableBanner");
    const gridToggleBtn = document.getElementById("btnToggleGridPreview");
    const copyMainBtn = document.getElementById("btnCopyScreenshot");
    const copyAllBtn = document.getElementById("btnCopyAllTogether");
    const copyPagesInlineBtn = document.getElementById("btnOpenCopyPages");
    if (isMultiPage) {
      tallBanner.classList.remove("hidden");
      const labelPrefix = totalPagesMeta > 1 ? `${totalPagesMeta} Paginated Pages` : `Long Screenshot`;
      document.getElementById("tallBannerTitle").textContent = `${labelPrefix} (${ss.width} × ${ss.height} px)`;
      gridToggleBtn.textContent = "View Multi-Column Sheet";
      if (copyMainBtn) {
        copyMainBtn.textContent =
          ss.width <= 960 && ss.capture_type !== "paginated_scroll"
            ? "Copy Screenshot (Sheet 1)"
            : "Copy Clear Page 1";
      }
      copyAllBtn?.classList.remove("hidden");
      copyPagesInlineBtn?.classList.remove("hidden");
      // Auto-select Multi-Page PDF (100% zero-zoom readable in Chrome/Edge) for multi-page captures
      if (ss.height > ss.width * 3.0 || totalPagesMeta > 1) {
        document.getElementById("exportFormatSelect").value = "PDF_MULTIPAGE";
      }
    } else {
      tallBanner.classList.add("hidden");
      if (copyMainBtn) copyMainBtn.textContent = "Copy Screenshot";
      copyAllBtn?.classList.add("hidden");
      copyPagesInlineBtn?.classList.add("hidden");
      document.getElementById("exportFormatSelect").value = ss.image_format === "JPG" ? "JPG" : "PNG";
    }

    const imgUrl = `${ss.image_url}?v=${encodeURIComponent(ss.updated_at || Date.now())}`;
    const viewport = document.getElementById("previewViewport");
    if (viewport) {
      viewport.scrollTop = 0;
      viewport.scrollLeft = 0;
    }

    this.updateExportControlsState();
    this.previewViewer.loadSource(imgUrl, {
      expectedWidth: ss.width,
      expectedHeight: ss.height,
      defaultZoom: "fit",
    });
  }

  clearActiveScreenshot() {
    this.activeScreenshot = null;
    this.previewViewer.clear();
    this.readerViewer.clear();
    document.getElementById("previewActiveWrap").classList.add("hidden");
    document.getElementById("previewEmptyState").classList.remove("hidden");
  }

  setZoom(modeOrScale) {
    this.previewViewer.setZoom(modeOrScale);
  }

  updateExportControlsState() {
    const fmt = document.getElementById("exportFormatSelect")?.value || "PNG";
    const colsSel = document.getElementById("exportColsSelect");
    const labelsWrap = document.getElementById("wrapExportLabels");
    const fit2048 = Boolean(document.getElementById("chkExportFit2048")?.checked);
    const warnEl = document.getElementById("compositeWarningBanner");

    const isComposite = fmt === "PNG_GRID" || fmt === "JPG_GRID";
    colsSel?.classList.toggle("hidden", !isComposite);
    labelsWrap?.classList.toggle("hidden", fmt !== "ZIP_PAGES");

    if (!warnEl || !this.activeScreenshot) {
      warnEl?.classList.add("hidden");
      return;
    }

    const w = Number(this.activeScreenshot.width || 0);
    const h = Number(this.activeScreenshot.height || 0);
    if (isComposite && w > 0 && h > 0) {
      const explicitCols = Number(colsSel?.value || 0);
      const autoCols = Math.max(2, Math.min(5, Math.ceil(Math.sqrt((h / w) * 1.45))));
      const cols = explicitCols >= 2 && explicitCols <= 5 ? explicitCols : autoCols;
      const rawEstW = cols * w + (cols - 1) * 24 + 48;
      if (fit2048 && rawEstW > 2048) {
        const pct = Math.round((2048 / rawEstW) * 100);
        warnEl.textContent = `Optional <=2048px Fit scales ${cols}-col composite (${rawEstW}px) to ${pct}% — uncheck Opt <=2048px Fit or use Mode B (Sequential Parts) to keep 100% native pixels.`;
        warnEl.classList.remove("hidden");
      } else if (rawEstW > 2600) {
        warnEl.textContent = `Composite width will be ~${rawEstW}px across ${cols} columns — standard viewers may shrink small text when fit-to-window. Inspect at 100%+ Zoom or export Mode B (Sequential Parts).`;
        warnEl.classList.remove("hidden");
      } else {
        warnEl.classList.add("hidden");
      }
    } else if (fit2048 && w > 2048) {
      warnEl.textContent = `Optional <=2048px Fit enabled: native ${w}px width will be scaled to 2048px on export.`;
      warnEl.classList.remove("hidden");
    } else {
      warnEl.classList.add("hidden");
    }
  }

  getActiveExportOptions(overrides = {}) {
    const format = overrides.format || document.getElementById("exportFormatSelect").value;
    const filename = overrides.filename ?? document.getElementById("exportFilenameInput").value.trim();
    const quality = overrides.quality ?? (Number(document.getElementById("exportQualitySlider").value) || 92);
    const cols = document.getElementById("exportColsSelect")?.value || "";
    const fitWidth = document.getElementById("chkExportFit2048")?.checked ? 2048 : 0;
    const includeLabels = Boolean(document.getElementById("chkExportIncludeLabels")?.checked);

    let normFmt = format;
    let pdfMode = overrides.pdfMode || "continuous";
    if (format === "PDF_CONTINUOUS") {
      normFmt = "PDF";
      pdfMode = "continuous";
    } else if (format === "PDF_MULTIPAGE") {
      normFmt = "PDF";
      pdfMode = "multipage";
    }

    return {
      format: normFmt,
      quality,
      filename,
      pdfMode,
      cols,
      fitWidth,
      includeLabels,
      ...this.claritySettings,
    };
  }

  async openFullscreenViewer({ forceSingleViewer = false } = {}) {
    if (!this.activeScreenshot) return;
    const ss = this.activeScreenshot;
    const readerModal = document.getElementById("fullReaderModal");
    const totalPagesMeta = Number(ss.metadata?.total_pages || 0);
    document.getElementById("readerTitle").textContent = ss.capture_folder
      ? `${ss.filename} — ${totalPagesMeta || 1} Pages (${ss.capture_folder})`
      : `${ss.filename} (${ss.width} × ${ss.height} px)`;

    const stage = document.getElementById("readerScrollStage");
    stage.querySelectorAll(".reader-paginated-stack").forEach((n) => n.remove());

    const v = encodeURIComponent(ss.updated_at || Date.now());
    if (!forceSingleViewer && ss.capture_folder && totalPagesMeta > 1) {
      this.readerViewer.stageEl.classList.add("hidden");
      const wrap = document.createElement("div");
      wrap.className = "reader-paginated-stack";
      wrap.style.cssText = "max-width:1100px;margin:0 auto;display:flex;flex-direction:column;gap:18px;";
      wrap.innerHTML = `<div class="notice-box">Loading ${totalPagesMeta} zero-overlap pages...</div>`;
      stage.appendChild(wrap);
      stage.scrollTop = 0;
      readerModal.classList.remove("hidden");

      try {
        const info = await apiFetch(`/api/screenshots/${ss.id}/pages/`);
        wrap.innerHTML = "";
        for (const p of info.pages || []) {
          const pCard = document.createElement("div");
          pCard.style.cssText = "background:var(--bg-card);border:1px solid var(--border);border-radius:10px;padding:12px;";
          const lbl = document.createElement("div");
          lbl.style.cssText = "font-size:12px;font-weight:700;margin-bottom:8px;color:var(--text-secondary);text-align:left;";
          lbl.textContent = `${p.filename || `Page ${p.page}`} · Page ${p.page} of ${p.total} (y=${p.y_start}..${p.y_end} px)`;
          const im = document.createElement("img");
          im.src = `${p.raw_url || p.image_url}&v=${v}`;
          im.alt = `Page ${p.page}`;
          im.loading = p.page <= 3 ? "eager" : "lazy";
          im.style.cssText = "display:block;width:100%;max-width:100%;height:auto;border-radius:6px;";
          pCard.appendChild(lbl);
          pCard.appendChild(im);
          wrap.appendChild(pCard);
        }
      } catch (err) {
        wrap.innerHTML = "";
        const errDiv = document.createElement("div");
        errDiv.className = "notice-box error";
        errDiv.textContent = err?.message || "Failed to load readable pages.";
        wrap.appendChild(errDiv);
      }
      return;
    }

    this.readerViewer.stageEl.classList.remove("hidden");
    stage.scrollTop = 0;
    stage.scrollLeft = 0;
    readerModal.classList.remove("hidden");
    await this.readerViewer.loadSource(`${ss.image_url}?v=${v}`, {
      expectedWidth: ss.width,
      expectedHeight: ss.height,
      defaultZoom: forceSingleViewer ? 1.0 : "fit",
    });
  }

  bindPreviewActions() {
    document.getElementById("btnZoomIn").addEventListener("click", () => {
      const next = this.zoomMode === "fit" ? 1.0 : this.zoomScale + 0.25;
      this.setZoom(next);
    });

    document.getElementById("btnZoomOut").addEventListener("click", () => {
      const next = this.zoomMode === "fit" ? 0.75 : this.zoomScale - 0.25;
      this.setZoom(next);
    });

    const zoomPresets = [
      ["btnZoomFit", "fit"],
      ["btnZoom100", 1.0],
      ["btnZoom150", 1.5],
      ["btnZoom200", 2.0],
      ["btnZoom300", 3.0],
      ["btnZoom400", 4.0],
    ];
    for (const [btnId, targetZoom] of zoomPresets) {
      document.getElementById(btnId)?.addEventListener("click", () => this.setZoom(targetZoom));
    }
    document.getElementById("btnZoomReset")?.addEventListener("click", () => this.previewViewer.resetView());

    document.getElementById("btnWheelZoomToggle")?.addEventListener("click", (e) => {
      const next = !this.previewViewer.wheelZoomEnabled;
      this.previewViewer.setWheelZoomEnabled(next);
      e.currentTarget.setAttribute("aria-pressed", String(next));
      e.currentTarget.classList.toggle("active", next);
      showToast(
        next ? "Mouse-wheel zoom enabled (scroll wheel zooms toward cursor)." : "Mouse-wheel zoom set to Ctrl+Wheel.",
        "info"
      );
    });

    // Optional Non-Destructive Text Clarity Drawer
    document.getElementById("btnToggleEnhance")?.addEventListener("click", () => {
      document.getElementById("enhanceOptionsDrawer")?.classList.toggle("hidden");
    });

    const syncEnhancerUI = () => {
      const mapping = [
        ["enhSharpnessSlider", "enhSharpnessVal", "sharpness", ""],
        ["enhContrastSlider", "enhContrastVal", "contrast", ""],
        ["enhBrightnessSlider", "enhBrightnessVal", "brightness", ""],
        ["enhDenoiseSlider", "enhDenoiseVal", "denoise", ""],
      ];
      for (const [slId, valId, key] of mapping) {
        const sl = document.getElementById(slId);
        const lb = document.getElementById(valId);
        if (sl) sl.value = String(this.claritySettings[key]);
        if (lb) lb.textContent = String(this.claritySettings[key]);
      }
      this.previewViewer.setEnhancementFilter(this.claritySettings);
      this.readerViewer.setEnhancementFilter(this.claritySettings);
    };

    for (const [slId, , key] of [
      ["enhSharpnessSlider", "enhSharpnessVal", "sharpness"],
      ["enhContrastSlider", "enhContrastVal", "contrast"],
      ["enhBrightnessSlider", "enhBrightnessVal", "brightness"],
      ["enhDenoiseSlider", "enhDenoiseVal", "denoise"],
    ]) {
      document.getElementById(slId)?.addEventListener("input", (e) => {
        this.claritySettings[key] = Number(e.target.value) || 0;
        syncEnhancerUI();
      });
    }

    document.getElementById("btnEnhPresetText")?.addEventListener("click", () => {
      this.claritySettings = { sharpness: 38, contrast: 14, brightness: 4, denoise: 22 };
      syncEnhancerUI();
      showToast("Text Clarity Preset applied to viewer & next export (original source unchanged).", "info");
    });

    document.getElementById("btnEnhReset")?.addEventListener("click", () => {
      this.claritySettings = { sharpness: 0, contrast: 0, brightness: 0, denoise: 0 };
      syncEnhancerUI();
    });

    document.getElementById("btnEnhSaveCopy")?.addEventListener("click", async () => {
      if (!this.activeScreenshot) return;
      try {
        const saved = await apiFetch(`/api/screenshots/${this.activeScreenshot.id}/enhance/`, {
          method: "POST",
          body: JSON.stringify({
            ...this.claritySettings,
            filename: `${(this.activeScreenshot.filename || "screenshot").replace(/\.[^.]+$/, "")}-enhanced`,
          }),
        });
        this.setActiveScreenshot(saved);
        await this.history.load(1);
        showToast("Saved non-destructive enhanced copy! Original remains intact.", "success");
      } catch (err) {
        showToast(err?.message || "Failed to save enhanced copy.", "error");
      }
    });

    document.getElementById("btnToggleGridPreview")?.addEventListener("click", () => {
      if (!this.activeScreenshot) return;
      this.previewGridMode = !this.previewGridMode;
      const btn = document.getElementById("btnToggleGridPreview");
      const viewport = document.getElementById("previewViewport");
      const v = encodeURIComponent(this.activeScreenshot.updated_at || Date.now());
      if (viewport) {
        viewport.scrollTop = 0;
        viewport.scrollLeft = 0;
      }
      if (this.previewGridMode) {
        const cols = document.getElementById("exportColsSelect")?.value || "";
        const colsQuery = cols ? `&cols=${encodeURIComponent(cols)}` : "";
        this.previewViewer.loadSource(`${this.activeScreenshot.image_url}?layout=grid${colsQuery}&v=${v}`, {
          defaultZoom: 1.0,
        });
        btn.textContent = "View Continuous Vertical";
      } else {
        this.previewViewer.loadSource(`${this.activeScreenshot.image_url}?v=${v}`, {
          expectedWidth: this.activeScreenshot.width,
          expectedHeight: this.activeScreenshot.height,
          defaultZoom: "fit",
        });
        btn.textContent = "View Multi-Column Sheet";
      }
    });

    const quickExport = async (format, pdfMode = "continuous") => {
      if (!this.activeScreenshot) return;
      try {
        await downloadScreenshotFile(
          this.activeScreenshot,
          this.getActiveExportOptions({ format, pdfMode })
        );
      } catch (err) {
        showToast(err.message, "error");
      }
    };

    document.getElementById("exportFormatSelect")?.addEventListener("change", () => this.updateExportControlsState());
    document.getElementById("exportColsSelect")?.addEventListener("change", () => this.updateExportControlsState());
    document.getElementById("chkExportFit2048")?.addEventListener("change", () => this.updateExportControlsState());

    document.getElementById("btnQuickGridPng")?.addEventListener("click", () => quickExport("PNG_GRID"));
    document.getElementById("btnQuickMultiPdf")?.addEventListener("click", () => quickExport("PDF", "multipage"));
    document.getElementById("btnQuickZipPages")?.addEventListener("click", () => quickExport("ZIP_PAGES"));

    // Fullscreen & 100% Reader Modal
    const readerModal = document.getElementById("fullReaderModal");
    document.getElementById("btnFullscreenPreview")?.addEventListener("click", () =>
      this.openFullscreenViewer({ forceSingleViewer: true })
    );
    document.getElementById("btnOpenFullReader")?.addEventListener("click", () =>
      this.openFullscreenViewer({ forceSingleViewer: false })
    );

    const readerZoomPresets = [
      ["btnReaderZoomFit", "fit"],
      ["btnReaderZoom100", 1.0],
      ["btnReaderZoom200", 2.0],
      ["btnReaderZoom300", 3.0],
      ["btnReaderZoom400", 4.0],
    ];
    for (const [btnId, z] of readerZoomPresets) {
      document.getElementById(btnId)?.addEventListener("click", () => this.readerViewer.setZoom(z));
    }
    document.getElementById("btnReaderZoomReset")?.addEventListener("click", () => this.readerViewer.resetView());
    document.getElementById("btnReaderNativeFs")?.addEventListener("click", () => {
      if (document.fullscreenElement) {
        document.exitFullscreen?.();
      } else {
        readerModal.requestFullscreen?.().catch(() => {});
      }
    });
    document.getElementById("btnReaderClose")?.addEventListener("click", () => {
      if (document.fullscreenElement) document.exitFullscreen?.();
      readerModal.classList.add("hidden");
    });
    document.getElementById("btnReaderCopyView")?.addEventListener("click", () => {
      if (!this.activeScreenshot) return;
      copyVisibleRegionToClipboard(
        document.getElementById("readerImage"),
        document.getElementById("readerScrollStage"),
        "Visible Reader View"
      );
    });
    document.getElementById("btnReaderCopy")?.addEventListener("click", () => {
      if (!this.activeScreenshot) return;
      this.handleCopyScreenshot(this.activeScreenshot);
    });
    document.getElementById("btnReaderPdf")?.addEventListener("click", () => quickExport("PDF", "multipage"));

    document.getElementById("btnCopyScreenshot").addEventListener("click", () => {
      if (!this.activeScreenshot) return;
      this.handleCopyScreenshot(this.activeScreenshot);
    });
    document.getElementById("btnCopyAllTogether")?.addEventListener("click", () => {
      if (!this.activeScreenshot) return;
      copyAllPagesRichHtmlToClipboard(this.activeScreenshot);
    });
    document.getElementById("btnBannerCopyAll")?.addEventListener("click", () => {
      if (!this.activeScreenshot) return;
      copyAllPagesRichHtmlToClipboard(this.activeScreenshot);
    });
    document.getElementById("btnOpenCopyPages")?.addEventListener("click", () => {
      if (!this.activeScreenshot) return;
      this.openCopyPagesStudio(this.activeScreenshot);
    });
    document.getElementById("btnBannerCopyPages")?.addEventListener("click", () => {
      if (!this.activeScreenshot) return;
      this.openCopyPagesStudio(this.activeScreenshot);
    });

    // Copy Readable Pages Studio Modal bindings
    const copyModal = document.getElementById("copyPagesModal");
    document.getElementById("btnCopyPagesClose")?.addEventListener("click", () => copyModal.classList.add("hidden"));
    document.getElementById("btnCopyModeSheets")?.addEventListener("click", () => this.switchCopyStudioLayout("sheets"));
    document.getElementById("btnCopyModePages")?.addEventListener("click", () => this.switchCopyStudioLayout("pages"));
    document.getElementById("btnModalCopyAll")?.addEventListener("click", () => {
      const state = this.copyPagesState;
      if (!state.screenshot) return;
      const items = state.layout === "sheets" ? state.sheets : state.pages;
      copyAllPagesRichHtmlToClipboard(state.screenshot, items);
    });
    document.getElementById("btnCopyNextPage")?.addEventListener("click", () => {
      const state = this.copyPagesState;
      const items = state.layout === "sheets" ? state.sheets : state.pages;
      if (!state.screenshot || !items.length) return;
      const targetIdx = Math.max(1, Math.min(items.length, state.nextItem || 1));
      this.copySpecificSection(targetIdx, state.layout);
    });
    document.getElementById("btnSaveAllPngs")?.addEventListener("click", async () => {
      const state = this.copyPagesState;
      const isSheets = state.layout === "sheets";
      const items = isSheets ? state.sheets : state.pages;
      if (!state.screenshot || !items.length) return;
      try {
        await saveAllCrispPngsDirectly(state.screenshot, items, isSheets ? "sheet" : "page");
      } catch (err) {
        showToast(err.message, "error");
      }
    });
    document.getElementById("btnDownloadCrispZip")?.addEventListener("click", async () => {
      const state = this.copyPagesState;
      if (!state.screenshot) return;
      const fmt = state.layout === "sheets" ? "ZIP_SHEETS" : "ZIP_PAGES";
      try {
        await downloadScreenshotFile(state.screenshot, { format: fmt });
      } catch (err) {
        showToast(err.message, "error");
      }
    });
    document.getElementById("btnCopyAllDocs")?.addEventListener("click", () => {
      const state = this.copyPagesState;
      if (!state.screenshot || !state.pages.length) return;
      const items = state.layout === "sheets" ? state.sheets : state.pages;
      copyAllPagesRichHtmlToClipboard(state.screenshot, items);
    });

    document.getElementById("exportQualitySlider").addEventListener("input", (e) => {
      document.getElementById("exportQualityLabel").textContent = `${e.target.value}%`;
    });

    document.getElementById("btnDownloadScreenshot").addEventListener("click", async () => {
      if (!this.activeScreenshot) return;
      try {
        await downloadScreenshotFile(this.activeScreenshot, this.getActiveExportOptions());
      } catch (err) {
        showToast(err.message, "error");
      }
    });

    document.getElementById("btnOpenEditor").addEventListener("click", () => {
      if (this.activeScreenshot) this.editor.open(this.activeScreenshot);
    });

    document.getElementById("btnSendToCompare").addEventListener("click", () => {
      if (!this.activeScreenshot) return;
      this.history.setComparePrimary(this.activeScreenshot);
      this.switchSection("compare");
    });

    document.getElementById("btnDeleteCurrent").addEventListener("click", async () => {
      if (!this.activeScreenshot) return;
      const ok = await confirmAction(
        "Delete Screenshot?",
        `Permanently remove "${this.activeScreenshot.filename}" from your library?`
      );
      if (!ok) return;
      try {
        await apiFetch(`/api/screenshots/${this.activeScreenshot.id}/`, { method: "DELETE" });
        this.clearActiveScreenshot();
        await this.history.load(1);
        showToast("Screenshot deleted.", "success");
      } catch (err) {
        showToast(err.message, "error");
      }
    });

    // Rename modal
    const renameModal = document.getElementById("renameModal");
    document.getElementById("btnRenameCurrent").addEventListener("click", () => {
      if (!this.activeScreenshot) return;
      document.getElementById("renameInput").value = this.activeScreenshot.filename.replace(/\.[^.]+$/, "");
      renameModal.classList.remove("hidden");
      document.getElementById("renameInput").focus();
    });
    document.getElementById("btnRenameCancel").addEventListener("click", () => renameModal.classList.add("hidden"));
    document.getElementById("btnRenameSave").addEventListener("click", async () => {
      if (!this.activeScreenshot) return;
      const newName = document.getElementById("renameInput").value.trim();
      if (!newName) return;
      try {
        const updated = await apiFetch(`/api/screenshots/${this.activeScreenshot.id}/`, {
          method: "PATCH",
          body: JSON.stringify({ filename: newName }),
        });
        renameModal.classList.add("hidden");
        this.setActiveScreenshot(updated);
        this.history.load(this.history.currentPage);
        showToast("Filename updated.", "success");
      } catch (err) {
        showToast(err.message, "error");
      }
    });
  }

  applyTheme(theme) {
    const t = theme === "light" ? "light" : "dark";
    document.documentElement.setAttribute("data-theme", t);
    document.getElementById("themeToggleLabel").textContent = t === "light" ? "Light Mode" : "Dark Mode";
    const sel = document.getElementById("setTheme");
    if (sel) sel.value = t;
  }

  applyPreferencesToUI(prefs) {
    this.applyTheme(prefs.theme || "dark");
    document.getElementById("setFormat").value = prefs.default_format || "PNG";
    document.getElementById("setQuality").value = prefs.default_quality || 92;
    document.getElementById("setViewport").value = prefs.default_viewport || "desktop";
    document.getElementById("setCustomW").value = prefs.custom_width || 1440;
    document.getElementById("setCustomH").value = prefs.custom_height || 900;
    document.getElementById("setMaxScroll").value = prefs.max_scroll_px || 35000;
    document.getElementById("setMaxDuration").value = prefs.max_duration_sec || 90;
    document.getElementById("setHideSticky").checked = prefs.hide_sticky_headers ?? true;
    document.getElementById("setWaitLazy").checked = prefs.wait_for_lazy_images ?? true;

    // Sync Capture Studio defaults
    document.getElementById("urlCaptureFormat").value = prefs.default_format || "PNG";
    document.getElementById("optHideSticky").checked = prefs.hide_sticky_headers ?? true;
    document.getElementById("optLazyImages").checked = prefs.wait_for_lazy_images ?? true;
    document.getElementById("optMaxScroll").value = prefs.max_scroll_px || 35000;
    document.getElementById("optMaxDuration").value = prefs.max_duration_sec || 90;
  }

  bindSettingsAndExtension() {
    document.getElementById("extServerUrlDisplay").value = window.location.origin;
    document.getElementById("extTokenInput").value = this.bootstrap.extensionToken || "";

    document.getElementById("btnToggleTokenVis").addEventListener("click", (e) => {
      const inp = document.getElementById("extTokenInput");
      const show = inp.type === "password";
      inp.type = show ? "text" : "password";
      e.target.textContent = show ? "Hide" : "Show";
    });

    document.getElementById("btnCopyToken").addEventListener("click", async () => {
      const token = document.getElementById("extTokenInput").value;
      try {
        await navigator.clipboard.writeText(token);
        showToast("Extension API token copied!", "success");
      } catch (_) {
        showToast("Could not copy automatically. Please highlight and copy the token.", "warning");
      }
    });

    document.getElementById("btnRotateToken").addEventListener("click", async () => {
      const ok = await confirmAction(
        "Rotate API Token?",
        "Existing Chrome Extension connections using the old token will need the new token."
      );
      if (!ok) return;
      try {
        const res = await apiFetch("/api/preferences/rotate-token/", { method: "POST" });
        document.getElementById("extTokenInput").value = res.extension_token;
        showToast("Generated new Extension API token.", "success");
      } catch (err) {
        showToast(err.message, "error");
      }
    });

    document.getElementById("btnThemeToggle").addEventListener("click", async () => {
      const current = document.documentElement.getAttribute("data-theme") || "dark";
      const next = current === "dark" ? "light" : "dark";
      this.applyTheme(next);
      try {
        await apiFetch("/api/preferences/", {
          method: "PATCH",
          body: JSON.stringify({ theme: next }),
        });
      } catch (_) {}
    });

    document.getElementById("settingsForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      const payload = {
        theme: document.getElementById("setTheme").value,
        default_format: document.getElementById("setFormat").value,
        default_quality: Number(document.getElementById("setQuality").value) || 92,
        default_viewport: document.getElementById("setViewport").value,
        custom_width: Number(document.getElementById("setCustomW").value) || 1440,
        custom_height: Number(document.getElementById("setCustomH").value) || 900,
        max_scroll_px: Number(document.getElementById("setMaxScroll").value) || 35000,
        max_duration_sec: Number(document.getElementById("setMaxDuration").value) || 90,
        hide_sticky_headers: document.getElementById("setHideSticky").checked,
        wait_for_lazy_images: document.getElementById("setWaitLazy").checked,
      };
      try {
        const updated = await apiFetch("/api/preferences/", {
          method: "PATCH",
          body: JSON.stringify(payload),
        });
        this.applyPreferencesToUI(updated);
        showToast("Preferences saved.", "success");
      } catch (err) {
        showToast(err.message, "error");
      }
    });

    const shortcutsModal = document.getElementById("shortcutsModal");
    document.getElementById("btnShortcutsHelp").addEventListener("click", () => shortcutsModal.classList.remove("hidden"));
    document.getElementById("btnShortcutsClose").addEventListener("click", () => shortcutsModal.classList.add("hidden"));
  }

  bindKeyboardShortcuts() {
    window.addEventListener("keydown", (e) => {
      const isCtrl = e.ctrlKey || e.metaKey;

      if (isCtrl && e.key === "Enter") {
        const urlEl = document.getElementById("urlInput");
        if (document.activeElement === urlEl || !document.getElementById("section-capture").classList.contains("hidden")) {
          if (urlEl.value.trim()) {
            e.preventDefault();
            this.capture.startUrlCapture();
          }
        }
      } else if (isCtrl && e.shiftKey && e.key.toLowerCase() === "c") {
        if (this.activeScreenshot) {
          e.preventDefault();
          this.handleCopyScreenshot(this.activeScreenshot);
        }
      } else if (isCtrl && e.shiftKey && e.key.toLowerCase() === "s") {
        if (this.activeScreenshot) {
          e.preventDefault();
          document.getElementById("btnDownloadScreenshot").click();
        }
      } else if (e.key === "Escape") {
        document.getElementById("shortcutsModal").classList.add("hidden");
        document.getElementById("renameModal").classList.add("hidden");
        document.getElementById("fullReaderModal")?.classList.add("hidden");
        document.getElementById("copyPagesModal")?.classList.add("hidden");
        this.capture._manualCleanup?.();
        this.capture.cancelActiveCapture();
      } else if (e.key === "?" && !["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement?.tagName)) {
        document.getElementById("shortcutsModal").classList.remove("hidden");
      }
    });
  }

  handleCopyScreenshot(ss = this.activeScreenshot) {
    if (!ss) return;
    const totalPagesMeta = Number(ss.metadata?.total_pages || 0);
    const isMultiPage =
      ss.height > ss.width * 2.5 || totalPagesMeta > 1 || ss.capture_type === "paginated_scroll";
    if (!isMultiPage) {
      copyScreenshotToClipboard(ss, { useGrid: false });
      return;
    }

    // For multi-page captures > 960px wide (laptop/desktop), always copy 1-Col Exact 100% Pages so text is never shrunk
    const defaultLayout = ss.width <= 960 && ss.capture_type !== "paginated_scroll" ? "sheets" : "pages";
    const copyOpts =
      defaultLayout === "sheets"
        ? {
            sheet: 1,
            successMessage: `Copied Sheet 1 (crisp clear text)! Paste with Ctrl+V, or copy remaining sheets below.`,
          }
        : {
            page: 1,
            successMessage: `Copied Page 1 (100% exact text size)! Paste with Ctrl+V, or copy remaining pages below.`,
          };

    const firstCopyPromise = copyScreenshotToClipboard(ss, copyOpts);
    this.openCopyPagesStudio(ss, { firstCopyPromise, layout: defaultLayout });
  }

  switchCopyStudioLayout(layout) {
    if (!this.copyPagesState.screenshot) return;
    this.copyPagesState.layout = layout === "pages" ? "pages" : "sheets";
    this.copyPagesState.copiedSet = new Set();
    this.copyPagesState.nextItem = 1;
    this.renderCopyStudioCards();
  }

  renderCopyStudioCards() {
    const state = this.copyPagesState;
    const ss = state.screenshot;
    if (!ss) return;
    const isSheets = state.layout === "sheets";
    const items = isSheets ? state.sheets : state.pages;
    const listEl = document.getElementById("copyPagesList");
    const titleEl = document.getElementById("copyPagesTitle");

    document.getElementById("btnCopyModeSheets")?.classList.toggle("active", isSheets);
    document.getElementById("btnCopyModePages")?.classList.toggle("active", !isSheets);

    const unitLabel = isSheets ? "Crisp 2-Col Sheets (<=1920px)" : "1-Col Exact 100% Pages";
    titleEl.textContent = `${ss.filename} — ${items.length} ${unitLabel}`;

    const v = encodeURIComponent(ss.updated_at || Date.now());
    listEl.innerHTML = "";
    for (const item of items) {
      const idx = isSheets ? item.sheet : item.page;
      const card = document.createElement("div");
      card.className = "card";
      card.id = `copyPageCard-${state.layout}-${idx}`;
      card.style.padding = "14px";

      const header = document.createElement("div");
      header.style.cssText =
        "display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap;margin-bottom:10px;";

      const meta = document.createElement("div");
      if (isSheets) {
        meta.innerHTML = `<strong>Sheet ${item.sheet} of ${item.total}</strong> <span class="meta-chip" style="margin-left:6px;">Parts ${item.part_start}–${item.part_end} · Clear <=1920px</span>`;
      } else {
        meta.innerHTML = `<strong>Page ${item.page} of ${item.total}</strong> <span class="meta-chip" style="margin-left:6px;">Rows y=${item.y_start}..${item.y_end} px · 100% Exact</span>`;
      }

      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "btn btn-sm btn-primary";
      btn.dataset.copyPageBtn = `${state.layout}-${idx}`;
      btn.textContent = isSheets ? `Copy Sheet ${idx} (Clear Text)` : `Copy Page ${idx} (100% Text)`;
      btn.addEventListener("click", () => this.copySpecificSection(idx, state.layout));

      header.appendChild(meta);
      header.appendChild(btn);

      const img = document.createElement("img");
      img.src = `${item.image_url}&v=${v}`;
      img.alt = `${ss.filename} ${isSheets ? "Sheet" : "Page"} ${idx} of ${item.total}`;
      img.loading = idx <= 2 ? "eager" : "lazy";
      img.style.cssText =
        "display:block;width:100%;max-width:100%;height:auto;border-radius:8px;border:1px solid var(--border);cursor:pointer;";
      img.title = `Click to Copy ${isSheets ? "Sheet" : "Page"} ${idx}`;
      img.addEventListener("click", () => this.copySpecificSection(idx, state.layout));

      card.appendChild(header);
      card.appendChild(img);
      listEl.appendChild(card);
    }
    this.updateCopyPagesControls();
  }

  async openCopyPagesStudio(ss, { firstCopyPromise = null, layout = null } = {}) {
    if (!ss) return;
    const modal = document.getElementById("copyPagesModal");
    const titleEl = document.getElementById("copyPagesTitle");
    const listEl = document.getElementById("copyPagesList");
    const bannerEl = document.getElementById("copyPagesBanner");
    const stageEl = document.getElementById("copyPagesStage");

    const preferredLayout =
      layout || (ss.width <= 960 && ss.capture_type !== "paginated_scroll" ? "sheets" : "pages");
    this.copyPagesState = {
      screenshot: ss,
      layout: preferredLayout,
      pages: [],
      sheets: [],
      copiedSet: new Set(),
      nextItem: 1,
    };

    titleEl.textContent = `${ss.filename} (${ss.width} × ${ss.height} px) — Loading crisp sections...`;
    listEl.innerHTML = `<div class="notice-box">Preparing <=1920px clear copy sections...</div>`;
    if (stageEl) stageEl.scrollTop = 0;
    modal.classList.remove("hidden");

    try {
      const info = await apiFetch(`/api/screenshots/${ss.id}/pages/`);
      this.copyPagesState.pages = info.pages || [];
      this.copyPagesState.sheets = info.sheets || [];
      this.renderCopyStudioCards();

      const items = preferredLayout === "sheets" ? this.copyPagesState.sheets : this.copyPagesState.pages;
      const unitWord = preferredLayout === "sheets" ? "Sheet" : "Page";

      if (firstCopyPromise) {
        const ok = await firstCopyPromise;
        if (ok) {
          this.markCopyPageDone(1, preferredLayout);
          bannerEl.innerHTML = `<strong>✓ ${unitWord} 1 of ${items.length} copied with clear <=1920px text!</strong> Paste in ChatGPT/WhatsApp/Paint (<code>Ctrl+V</code>), then click <strong>Copy ${unitWord} ${this.copyPagesState.nextItem} →</strong> (or click <strong>Download All (.ZIP)</strong> to drop all crisp PNGs at once).`;
        }
      } else {
        bannerEl.innerHTML = `Every section below stays <strong>crisp and <=1920px wide</strong> so pasting into ChatGPT, WhatsApp, or Paint never blurs or shrinks text. Or click <strong>Download All (.ZIP)</strong> to drag all PNGs at once.`;
      }
      this.updateCopyPagesControls();
    } catch (err) {
      listEl.innerHTML = "";
      const errDiv = document.createElement("div");
      errDiv.className = "notice-box error";
      errDiv.textContent = `Failed to load readable sections: ${err?.message || "Unexpected error"}`;
      listEl.appendChild(errDiv);
    }
  }

  markCopyPageDone(idx, layout = this.copyPagesState.layout) {
    const state = this.copyPagesState;
    if (state.layout !== layout) return;
    const items = state.layout === "sheets" ? state.sheets : state.pages;
    const total = items.length || 1;
    state.copiedSet.add(idx);
    state.nextItem = idx < total ? idx + 1 : 1;

    const btn = document.querySelector(`[data-copy-page-btn="${state.layout}-${idx}"]`);
    const unitWord = state.layout === "sheets" ? "Sheet" : "Page";
    if (btn) {
      btn.textContent = `✓ ${unitWord} ${idx} Copied (Click to Copy Again)`;
      btn.classList.remove("btn-primary");
    }
    this.updateCopyPagesControls();
  }

  updateCopyPagesControls() {
    const state = this.copyPagesState;
    const isSheets = state.layout === "sheets";
    const items = isSheets ? state.sheets : state.pages;
    const total = items.length || 0;
    const unitWord = isSheets ? "Sheet" : "Page";
    const chip = document.getElementById("copyPagesProgressChip");
    const nextBtn = document.getElementById("btnCopyNextPage");
    if (chip) chip.textContent = `${state.copiedSet.size} / ${total} Copied`;
    if (nextBtn) {
      nextBtn.textContent = total > 1 ? `Copy ${unitWord} ${state.nextItem} of ${total} →` : `Copy ${unitWord} 1`;
    }
  }

  async copySpecificSection(idx, layout = this.copyPagesState.layout) {
    const state = this.copyPagesState;
    if (!state.screenshot) return;
    const isSheets = layout === "sheets";
    const items = isSheets ? state.sheets : state.pages;
    const unitWord = isSheets ? "Sheet" : "Page";
    const card = document.getElementById(`copyPageCard-${layout}-${idx}`);
    if (card) card.scrollIntoView({ behavior: "smooth", block: "nearest" });

    const opts = isSheets
      ? {
          sheet: idx,
          successMessage: `Copied Sheet ${idx} of ${items.length} (crisp <=1920px text)! Paste with Ctrl+V.`,
        }
      : {
          page: idx,
          successMessage: `Copied Page ${idx} of ${items.length} (100% exact text)! Paste with Ctrl+V.`,
        };

    const ok = await copyScreenshotToClipboard(state.screenshot, opts);
    if (ok) {
      this.markCopyPageDone(idx, layout);
      const bannerEl = document.getElementById("copyPagesBanner");
      if (bannerEl) {
        bannerEl.innerHTML = `<strong>✓ ${unitWord} ${idx} of ${items.length} copied!</strong> Paste with <code>Ctrl+V</code>, then click <strong>Copy ${unitWord} ${state.nextItem} →</strong>.`;
      }
    }
  }
}

document.addEventListener("DOMContentLoaded", () => {
  window.snapForgeApp = new SnapForgeApp();
});
