/**
 * SmartImageViewer — Native-resolution tiled HTML5 Canvas image viewer.
 *
 * Separates four distinct concepts clearly:
 *   1. Source Resolution      (original naturalWidth x naturalHeight PNG/JPG)
 *   2. Canvas Internal Size   (chunked <=2048px vertical ImageBitmap tiles)
 *   3. Display Viewport Size  (viewport-sized DPR canvas; avoids GPU texture caps)
 *   4. Zoom & Pan Camera      (Fit, 100%-400%, cursor-centered wheel zoom, drag pan)
 *
 * Original source pixels are never modified or permanently downscaled.
 */

const TILE_HEIGHT_PX = 2048;

export class SmartImageViewer {
  /**
   * @param {Object} opts
   * @param {HTMLElement} opts.viewportEl Scrollable container element
   * @param {HTMLImageElement} opts.backingImgEl Underlying <img> element (kept in sync for dimensions & copyRegion)
   * @param {HTMLElement|null} opts.readoutEl Zoom readout element
   * @param {HTMLElement|null} opts.scaleInfoEl Optional resolution comparison chip
   * @param {Function|null} opts.onStateChange Callback fired when zoom/load changes
   */
  constructor({ viewportEl, backingImgEl, readoutEl = null, scaleInfoEl = null, onStateChange = null }) {
    this.viewportEl = viewportEl;
    this.imgEl = backingImgEl;
    this.readoutEl = readoutEl;
    this.scaleInfoEl = scaleInfoEl;
    this.onStateChange = onStateChange;

    this.sourceWidth = 0;
    this.sourceHeight = 0;
    this.zoomMode = "fit"; // "fit" | "scale"
    this.zoomScale = 1.0;
    this.wheelZoomEnabled = false;
    this.tiles = []; // [{ y0, h, bitmap }]
    this.loadGeneration = 0;
    this.rafId = null;
    this.enhancerState = {
      sharpness: 0,
      contrast: 0,
      brightness: 0,
      denoise: 0,
    };

    this._buildLayerDom();
    this._bindEvents();
  }

  _buildLayerDom() {
    this.viewportEl.classList.add("smart-viewer-viewport");

    this.stageEl = document.createElement("div");
    this.stageEl.className = "smart-viewer-stage";

    this.canvasEl = document.createElement("canvas");
    this.canvasEl.className = "smart-viewer-canvas";
    this.ctx = this.canvasEl.getContext("2d", { alpha: true, willReadFrequently: true });

    // Move backing <img> inside stageEl so getBoundingClientRect() mirrors virtual zoomed size
    this.imgEl.classList.add("smart-viewer-shadow-img");
    this.stageEl.appendChild(this.imgEl);

    this.stickyFrameEl = document.createElement("div");
    this.stickyFrameEl.className = "smart-viewer-sticky";
    this.stickyFrameEl.appendChild(this.canvasEl);
    this.stageEl.appendChild(this.stickyFrameEl);

    this.viewportEl.appendChild(this.stageEl);
  }

  _bindEvents() {
    this.viewportEl.addEventListener("scroll", () => this.scheduleDraw(), { passive: true });

    // Drag-to-pan across zoomed viewport
    let panning = false;
    let panStartX = 0;
    let panStartY = 0;
    let panScrollLeft = 0;
    let panScrollTop = 0;

    this.viewportEl.addEventListener("pointerdown", (e) => {
      if (e.button !== 0 || e.target.closest("button, input, select")) return;
      e.preventDefault();
      panning = true;
      panStartX = e.clientX;
      panStartY = e.clientY;
      panScrollLeft = this.viewportEl.scrollLeft;
      panScrollTop = this.viewportEl.scrollTop;
      this.viewportEl.classList.add("is-panning");
      try {
        this.viewportEl.setPointerCapture(e.pointerId);
      } catch (_) {}
    });

    this.viewportEl.addEventListener("pointermove", (e) => {
      if (!panning) return;
      const dx = e.clientX - panStartX;
      const dy = e.clientY - panStartY;
      this.viewportEl.scrollLeft = panScrollLeft - dx;
      this.viewportEl.scrollTop = panScrollTop - dy;
    });

    const endPan = (e) => {
      if (!panning) return;
      panning = false;
      this.viewportEl.classList.remove("is-panning");
      try {
        this.viewportEl.releasePointerCapture(e.pointerId);
      } catch (_) {}
    };
    this.viewportEl.addEventListener("pointerup", endPan);
    this.viewportEl.addEventListener("pointercancel", endPan);

    // Cursor-anchored smooth wheel zoom (Ctrl+Wheel always, or bare wheel when Wheel Zoom toggle is ON)
    this.viewportEl.addEventListener(
      "wheel",
      (e) => {
        if (!e.ctrlKey && !e.metaKey && !this.wheelZoomEnabled) return;
        if (!this.sourceWidth || !this.sourceHeight) return;
        e.preventDefault();

        const curScale = this.getEffectiveScale();
        const factor = e.deltaY < 0 ? 1.15 : 1 / 1.15;
        const nextScale = Math.max(0.15, Math.min(4.0, Number((curScale * factor).toFixed(3))));
        if (Math.abs(nextScale - curScale) < 0.002) return;

        const vpRect = this.viewportEl.getBoundingClientRect();
        const cursorVpX = e.clientX - vpRect.left;
        const cursorVpY = e.clientY - vpRect.top;
        const docX = (this.viewportEl.scrollLeft + cursorVpX) / Math.max(0.01, curScale);
        const docY = (this.viewportEl.scrollTop + cursorVpY) / Math.max(0.01, curScale);

        this.setZoom(nextScale);

        this.viewportEl.scrollLeft = Math.max(0, docX * this.zoomScale - cursorVpX);
        this.viewportEl.scrollTop = Math.max(0, docY * this.zoomScale - cursorVpY);
      },
      { passive: false }
    );

    if (typeof ResizeObserver !== "undefined") {
      this._ro = new ResizeObserver(() => {
        if (this.zoomMode === "fit") this._syncStageDimensions();
        this.scheduleDraw();
      });
      this._ro.observe(this.viewportEl);
    }
  }

  /**
   * Release all ImageBitmap strips safely to prevent memory leaks on long sessions.
   */
  disposeTiles() {
    for (const t of this.tiles) {
      if (t.bitmap && typeof t.bitmap.close === "function") {
        try {
          t.bitmap.close();
        } catch (_) {}
      }
    }
    this.tiles = [];
  }

  clear() {
    this.loadGeneration += 1;
    this.disposeTiles();
    this.sourceWidth = 0;
    this.sourceHeight = 0;
    this.imgEl.removeAttribute("src");
    this.stageEl.style.width = "0px";
    this.stageEl.style.height = "0px";
    if (this.ctx) {
      this.ctx.clearRect(0, 0, this.canvasEl.width, this.canvasEl.height);
    }
  }

  setWheelZoomEnabled(enabled) {
    this.wheelZoomEnabled = Boolean(enabled);
    this.viewportEl.classList.toggle("wheel-zoom-active", this.wheelZoomEnabled);
  }

  resetView() {
    this.viewportEl.scrollLeft = 0;
    this.viewportEl.scrollTop = 0;
    this.setZoom("fit");
  }

  setEnhancementFilter(filterPatch = {}) {
    this.enhancerState = {
      sharpness: Number(filterPatch.sharpness || 0),
      contrast: Number(filterPatch.contrast || 0),
      brightness: Number(filterPatch.brightness || 0),
      denoise: Number(filterPatch.denoise || 0),
    };
    this.scheduleDraw();
  }

  /**
   * Load an image URL into the viewer at full native resolution and chunk into
   * GPU-safe <=2048px vertical ImageBitmap tiles asynchronously.
   */
  loadSource(url, { expectedWidth = 0, expectedHeight = 0, defaultZoom = "fit" } = {}) {
    const gen = ++this.loadGeneration;
    this.disposeTiles();
    this.sourceWidth = Number(expectedWidth || 0);
    this.sourceHeight = Number(expectedHeight || 0);

    return new Promise((resolve, reject) => {
      const loader = this.imgEl;
      loader.onload = async () => {
        if (gen !== this.loadGeneration) return resolve(false);
        this.sourceWidth = loader.naturalWidth || this.sourceWidth || 1200;
        this.sourceHeight = loader.naturalHeight || this.sourceHeight || 800;

        this.setZoom(defaultZoom);
        this.scheduleDraw();

        // Build vertical <=2048px ImageBitmap tiles in chunks so GPU textures stay crisp even at 100,000px+ height
        await this._buildImageTiles(loader, gen);
        if (gen !== this.loadGeneration) return resolve(false);
        this.scheduleDraw();
        resolve(true);
      };
      loader.onerror = () => {
        if (gen === this.loadGeneration) reject(new Error("Failed to load screenshot image."));
      };
      loader.src = url;
    });
  }

  async _buildImageTiles(sourceImg, gen) {
    if (typeof createImageBitmap !== "function") return;
    const w = sourceImg.naturalWidth;
    const h = sourceImg.naturalHeight;
    if (!w || !h) return;

    const nextTiles = [];
    try {
      for (let y0 = 0; y0 < h; y0 += TILE_HEIGHT_PX) {
        if (gen !== this.loadGeneration) {
          nextTiles.forEach((t) => t.bitmap?.close?.());
          return;
        }
        const sliceH = Math.min(TILE_HEIGHT_PX, h - y0);
        const bm = await createImageBitmap(sourceImg, 0, y0, w, sliceH);
        nextTiles.push({ y0, h: sliceH, bitmap: bm });
        // Render progressively as the first strips arrive so ultra-tall images never freeze UI
        if (y0 === 0 && gen === this.loadGeneration) {
          this.tiles = nextTiles.slice();
          this.scheduleDraw();
        }
        await new Promise((r) => setTimeout(r, 0));
      }
      if (gen === this.loadGeneration) {
        this.tiles = nextTiles;
      } else {
        nextTiles.forEach((t) => t.bitmap?.close?.());
      }
    } catch (_) {
      // Clean fallback: drawImage directly from backing HTMLImageElement when ImageBitmap slicing isn't supported
      nextTiles.forEach((t) => t.bitmap?.close?.());
    }
  }

  getFitScale() {
    if (!this.sourceWidth) return 1.0;
    const availW = Math.max(240, (this.viewportEl.clientWidth || 900) - 40);
    return Math.min(1.0, availW / this.sourceWidth);
  }

  getEffectiveScale() {
    return this.zoomMode === "fit" ? this.getFitScale() : this.zoomScale;
  }

  setZoom(modeOrScale) {
    if (modeOrScale === "fit") {
      this.zoomMode = "fit";
      this.viewportEl.classList.add("fit-mode");
      if (this.readoutEl) this.readoutEl.textContent = "Fit";
    } else {
      this.zoomMode = "scale";
      this.zoomScale = Math.max(0.15, Math.min(4.0, Number(modeOrScale) || 1.0));
      this.viewportEl.classList.remove("fit-mode");
      if (this.readoutEl) this.readoutEl.textContent = `${Math.round(this.zoomScale * 100)}%`;
    }

    this._syncStageDimensions();
    this._updateScaleChip();
    this.scheduleDraw();
    this.onStateChange?.({ zoomMode: this.zoomMode, zoomScale: this.getEffectiveScale() });
  }

  _syncStageDimensions() {
    if (!this.sourceWidth || !this.sourceHeight) return;
    const scale = this.getEffectiveScale();
    const dispW = Math.max(1, Math.round(this.sourceWidth * scale));
    const dispH = Math.max(1, Math.round(this.sourceHeight * scale));

    this.stageEl.style.width = `${dispW}px`;
    this.stageEl.style.height = `${dispH}px`;
    this.imgEl.style.width = `${dispW}px`;
    this.imgEl.style.height = `${dispH}px`;
  }

  _updateScaleChip() {
    if (!this.scaleInfoEl || !this.sourceWidth) return;
    const scale = this.getEffectiveScale();
    const dispW = Math.round(this.sourceWidth * scale);
    const dispH = Math.round(this.sourceHeight * scale);
    const pct = Math.round(scale * 100);
    this.scaleInfoEl.textContent = `Source: ${this.sourceWidth}×${this.sourceHeight} · View: ${dispW}×${dispH} (${pct}%)`;
  }

  scheduleDraw() {
    if (this.rafId !== null) return;
    this.rafId = requestAnimationFrame(() => {
      this.rafId = null;
      this.drawVisibleRegion();
    });
  }

  drawVisibleRegion() {
    if (!this.ctx || !this.sourceWidth || !this.sourceHeight) return;
    const vpW = Math.max(1, this.viewportEl.clientWidth - 28);
    const vpH = Math.max(1, this.viewportEl.clientHeight - 28);
    const scale = this.getEffectiveScale();
    const dispW = Math.max(1, Math.round(this.sourceWidth * scale));
    const dispH = Math.max(1, Math.round(this.sourceHeight * scale));

    const canvasCssW = Math.min(vpW, dispW);
    const canvasCssH = Math.min(vpH, dispH);
    const dpr = Math.min(window.devicePixelRatio || 1, 2.5);

    const targetW = Math.max(1, Math.round(canvasCssW * dpr));
    const targetH = Math.max(1, Math.round(canvasCssH * dpr));
    if (this.canvasEl.width !== targetW || this.canvasEl.height !== targetH) {
      this.canvasEl.width = targetW;
      this.canvasEl.height = targetH;
      this.canvasEl.style.width = `${canvasCssW}px`;
      this.canvasEl.style.height = `${canvasCssH}px`;
    }

    const scrollLeft = Math.max(0, Math.min(Math.max(0, dispW - canvasCssW), this.viewportEl.scrollLeft));
    const scrollTop = Math.max(0, Math.min(Math.max(0, dispH - canvasCssH), this.viewportEl.scrollTop));

    this.stickyFrameEl.style.left = `${scrollLeft}px`;
    this.stickyFrameEl.style.top = `${scrollTop}px`;
    this.stickyFrameEl.style.width = `${canvasCssW}px`;
    this.stickyFrameEl.style.height = `${canvasCssH}px`;

    const ctx = this.ctx;
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.clearRect(0, 0, targetW, targetH);

    // Optional real-time non-destructive luminance contrast / brightness preview filter
    const bri = 100 + Math.round(this.enhancerState.brightness * 1.0);
    const con = 100 + Math.round(this.enhancerState.contrast * 1.4);
    ctx.filter =
      bri !== 100 || con !== 100 ? `brightness(${Math.max(50, bri)}%) contrast(${Math.max(50, con)}%)` : "none";

    // High quality downsampling when zoomed out (< 100%), crisp pixel edges at extreme zoom (>= 300%)
    ctx.imageSmoothingEnabled = scale < 3.0;
    ctx.imageSmoothingQuality = "high";

    const visSrcX = Math.max(0, Math.min(Math.max(0, this.sourceWidth - 1), scrollLeft / scale));
    const visSrcY = Math.max(0, Math.min(Math.max(0, this.sourceHeight - 1), scrollTop / scale));
    const visSrcW = Math.max(1, Math.min(this.sourceWidth - visSrcX, canvasCssW / scale));
    const visSrcH = Math.max(1, Math.min(this.sourceHeight - visSrcY, canvasCssH / scale));
    const destDrawW = Math.min(targetW, visSrcW * scale * dpr);

    if (this.tiles.length > 0) {
      const yEnd = visSrcY + visSrcH;
      for (const tile of this.tiles) {
        const tileEnd = tile.y0 + tile.h;
        if (tileEnd <= visSrcY || tile.y0 >= yEnd) continue;
        const interY0 = Math.max(visSrcY, tile.y0);
        const interY1 = Math.min(yEnd, tileEnd);
        const interH = interY1 - interY0;
        if (interH <= 0) continue;

        const srcLocalY = interY0 - tile.y0;
        const destY = (interY0 - visSrcY) * scale * dpr;
        const destH = interH * scale * dpr;
        ctx.drawImage(
          tile.bitmap,
          visSrcX,
          srcLocalY,
          visSrcW,
          interH,
          0,
          destY,
          destDrawW,
          destH
        );
      }
    } else if (this.imgEl.complete && this.imgEl.naturalWidth > 0) {
      ctx.drawImage(
        this.imgEl,
        visSrcX,
        visSrcY,
        visSrcW,
        visSrcH,
        0,
        0,
        destDrawW,
        visSrcH * scale * dpr
      );
    }

    ctx.filter = "none";

    // Optional lightweight halo-safe luminance unsharp pass on the visible viewport slice only!
    if (this.enhancerState.sharpness > 0 || this.enhancerState.denoise > 0) {
      this._applyViewportClarityOverlay(targetW, targetH);
    }
  }

  /**
   * Apply gentle halo-clamped text clarity / denoise strictly on the rendered viewport buffer
   * (zero mutation of source ImageBitmaps or stored screenshot pixels).
   */
  _applyViewportClarityOverlay(w, h) {
    if (w < 8 || h < 8 || w * h > 4200000) return;
    const imgData = this.ctx.getImageData(0, 0, w, h);
    const data = imgData.data;
    const src = new Uint8ClampedArray(data);
    const sharpAmt = Math.max(0, Math.min(1, this.enhancerState.sharpness / 100)) * 0.85;
    const denoiseAmt = Math.max(0, Math.min(1, this.enhancerState.denoise / 100)) * 0.65;
    const stride = w * 4;

    for (let y = 1; y < h - 1; y++) {
      const row = y * stride;
      for (let x = 1; x < w - 1; x++) {
        const i = row + x * 4;
        const cL = 0.299 * src[i] + 0.587 * src[i + 1] + 0.114 * src[i + 2];
        const blurL =
          0.25 * (0.299 * src[i - 4] + 0.587 * src[i - 3] + 0.114 * src[i - 2]) +
          0.25 * (0.299 * src[i + 4] + 0.587 * src[i + 5] + 0.114 * src[i + 6]) +
          0.25 * (0.299 * src[i - stride] + 0.587 * src[i - stride + 1] + 0.114 * src[i - stride + 2]) +
          0.25 * (0.299 * src[i + stride] + 0.587 * src[i + stride + 1] + 0.114 * src[i + stride + 2]);

        let deltaL = 0;
        const detail = cL - blurL;
        // Denoise flattens sub-threshold background speckle without touching crisp character edges
        if (denoiseAmt > 0 && Math.abs(detail) < 12) {
          deltaL -= detail * denoiseAmt;
        }
        // Halo-clamped sharpen boosts medium/strong text strokes only
        if (sharpAmt > 0 && Math.abs(detail) >= 4) {
          const boost = Math.max(-28, Math.min(28, detail * sharpAmt));
          deltaL += boost;
        }

        if (deltaL !== 0) {
          data[i] = Math.max(0, Math.min(255, src[i] + deltaL));
          data[i + 1] = Math.max(0, Math.min(255, src[i + 1] + deltaL));
          data[i + 2] = Math.max(0, Math.min(255, src[i + 2] + deltaL));
        }
      }
    }
    this.ctx.putImageData(imgData, 0, 0);
  }
}
