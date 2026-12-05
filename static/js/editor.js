/**
 * Built-in Professional Screenshot Editor:
 * Crop, Resize, Rotate, Flip, Text, Rectangles, Arrows, Freehand Draw,
 * Blur/Redact Area, Undo, Redo, Reset, Save as Copy / Overwrite, Download.
 */

import { apiFetch, confirmAction, showToast } from "./api.js";

export class ScreenshotEditor {
  constructor({ onSaved }) {
    this.onSaved = onSaved;
    this.modal = document.getElementById("editorModal");
    this.canvas = document.getElementById("editorCanvas");
    this.ctx = this.canvas.getContext("2d", { willReadFrequently: true });

    this.screenshot = null;
    this.activeTool = "crop";
    this.undoStack = [];
    this.redoStack = [];
    this.originalCanvas = null;

    this.isDrawing = false;
    this.startPt = null;
    this.currentPt = null;
    this.pendingCrop = null;
    this.snapshotBeforeDrag = null;
    this.freehandPts = [];

    this.bindEvents();
  }

  open(screenshot) {
    if (!screenshot?.image_url) return;
    this.screenshot = screenshot;
    this.undoStack = [];
    this.redoStack = [];
    this.pendingCrop = null;
    document.getElementById("btnEdApplyCrop").disabled = true;

    const baseName = (screenshot.filename || "screenshot").replace(/\.[^.]+$/, "");
    document.getElementById("edSaveFilename").value = `${baseName}-edited`;

    const img = new Image();
    img.crossOrigin = "anonymous";
    img.onload = () => {
      this.canvas.width = img.naturalWidth;
      this.canvas.height = img.naturalHeight;
      this.ctx.drawImage(img, 0, 0);

      this.originalCanvas = document.createElement("canvas");
      this.originalCanvas.width = img.naturalWidth;
      this.originalCanvas.height = img.naturalHeight;
      this.originalCanvas.getContext("2d").drawImage(img, 0, 0);

      this.pushUndoState(true);
      this.updateDimensionsUI();
      this.modal.classList.remove("hidden");
    };
    img.onerror = () => showToast("Failed to load image into editor.", "error");
    img.src = screenshot.image_url;
  }

  close() {
    this.modal.classList.add("hidden");
    // Release large offscreen undo/redo buffers promptly to keep browser memory low
    const freeCanvas = (c) => {
      if (!c) return;
      c.width = 0;
      c.height = 0;
    };
    this.undoStack.forEach(freeCanvas);
    this.redoStack.forEach(freeCanvas);
    freeCanvas(this.originalCanvas);
    this.undoStack = [];
    this.redoStack = [];
    this.originalCanvas = null;
    this.snapshotBeforeDrag = null;
  }

  updateDimensionsUI() {
    const w = this.canvas.width;
    const h = this.canvas.height;
    document.getElementById("editorDimsLabel").textContent = `${w} × ${h} px`;
    document.getElementById("edResizeW").value = w;
    document.getElementById("edResizeH").value = h;
  }

  pushUndoState(isInitial = false) {
    const snap = document.createElement("canvas");
    snap.width = this.canvas.width;
    snap.height = this.canvas.height;
    snap.getContext("2d").drawImage(this.canvas, 0, 0);
    this.undoStack.push(snap);
    const maxHistory = this.canvas.width * this.canvas.height > 12_000_000 ? 6 : 20;
    while (this.undoStack.length > maxHistory) {
      const dropped = this.undoStack.shift();
      if (dropped) {
        dropped.width = 0;
        dropped.height = 0;
      }
    }
    if (!isInitial) {
      this.redoStack.forEach((c) => {
        c.width = 0;
        c.height = 0;
      });
      this.redoStack = [];
    }
    this.syncHistoryButtons();
  }

  syncHistoryButtons() {
    document.getElementById("btnEdUndo").disabled = this.undoStack.length <= 1;
    document.getElementById("btnEdRedo").disabled = this.redoStack.length === 0;
  }

  restoreCanvasFrom(snapCanvas) {
    this.canvas.width = snapCanvas.width;
    this.canvas.height = snapCanvas.height;
    this.ctx.drawImage(snapCanvas, 0, 0);
    this.pendingCrop = null;
    document.getElementById("btnEdApplyCrop").disabled = true;
    this.updateDimensionsUI();
    this.syncHistoryButtons();
  }

  undo() {
    if (this.undoStack.length <= 1) return;
    const current = this.undoStack.pop();
    this.redoStack.push(current);
    const prev = this.undoStack[this.undoStack.length - 1];
    this.restoreCanvasFrom(prev);
  }

  redo() {
    if (!this.redoStack.length) return;
    const next = this.redoStack.pop();
    this.undoStack.push(next);
    this.restoreCanvasFrom(next);
  }

  resetOriginal() {
    if (!this.originalCanvas) return;
    this.canvas.width = this.originalCanvas.width;
    this.canvas.height = this.originalCanvas.height;
    this.ctx.drawImage(this.originalCanvas, 0, 0);
    this.pushUndoState();
    this.updateDimensionsUI();
    showToast("Reset canvas to original screenshot.", "info");
  }

  getCanvasCoords(e) {
    const rect = this.canvas.getBoundingClientRect();
    const sx = this.canvas.width / Math.max(1, rect.width);
    const sy = this.canvas.height / Math.max(1, rect.height);
    return {
      x: Math.max(0, Math.min(this.canvas.width, (e.clientX - rect.left) * sx)),
      y: Math.max(0, Math.min(this.canvas.height, (e.clientY - rect.top) * sy)),
    };
  }

  drawArrow(ctx, x1, y1, x2, y2, color, lineWidth) {
    const headLen = Math.max(14, lineWidth * 4);
    const angle = Math.atan2(y2 - y1, x2 - x1);
    ctx.save();
    ctx.strokeStyle = color;
    ctx.fillStyle = color;
    ctx.lineWidth = lineWidth;
    ctx.lineCap = "round";
    ctx.beginPath();
    ctx.moveTo(x1, y1);
    ctx.lineTo(x2 - Math.cos(angle) * (headLen * 0.6), y2 - Math.sin(angle) * (headLen * 0.6));
    ctx.stroke();

    ctx.beginPath();
    ctx.moveTo(x2, y2);
    ctx.lineTo(x2 - headLen * Math.cos(angle - Math.PI / 6), y2 - headLen * Math.sin(angle - Math.PI / 6));
    ctx.lineTo(x2 - headLen * Math.cos(angle + Math.PI / 6), y2 - headLen * Math.sin(angle + Math.PI / 6));
    ctx.closePath();
    ctx.fill();
    ctx.restore();
  }

  applyBlurRegion(x, y, w, h) {
    const rx = Math.max(0, Math.round(x));
    const ry = Math.max(0, Math.round(y));
    const rw = Math.min(this.canvas.width - rx, Math.round(w));
    const rh = Math.min(this.canvas.height - ry, Math.round(h));
    if (rw < 4 || rh < 4) return;

    // Downscale + blur + upscale pixelation pass guarantees full redaction everywhere
    const blockSize = Math.max(8, Math.round(Math.min(rw, rh) / 14));
    const tmp = document.createElement("canvas");
    tmp.width = Math.max(1, Math.round(rw / blockSize));
    tmp.height = Math.max(1, Math.round(rh / blockSize));
    const tctx = tmp.getContext("2d");
    tctx.drawImage(this.canvas, rx, ry, rw, rh, 0, 0, tmp.width, tmp.height);

    this.ctx.save();
    this.ctx.imageSmoothingEnabled = true;
    this.ctx.filter = "blur(6px)";
    this.ctx.drawImage(tmp, 0, 0, tmp.width, tmp.height, rx, ry, rw, rh);
    this.ctx.filter = "none";
    this.ctx.drawImage(tmp, 0, 0, tmp.width, tmp.height, rx, ry, rw, rh);
    this.ctx.restore();
  }

  rotate90(clockwise = true) {
    const src = document.createElement("canvas");
    src.width = this.canvas.width;
    src.height = this.canvas.height;
    src.getContext("2d").drawImage(this.canvas, 0, 0);

    this.canvas.width = src.height;
    this.canvas.height = src.width;
    this.ctx.save();
    this.ctx.translate(this.canvas.width / 2, this.canvas.height / 2);
    this.ctx.rotate((clockwise ? 90 : -90) * (Math.PI / 180));
    this.ctx.drawImage(src, -src.width / 2, -src.height / 2);
    this.ctx.restore();

    this.pushUndoState();
    this.updateDimensionsUI();
  }

  flipHorizontal() {
    const src = document.createElement("canvas");
    src.width = this.canvas.width;
    src.height = this.canvas.height;
    src.getContext("2d").drawImage(this.canvas, 0, 0);

    this.ctx.save();
    this.ctx.translate(this.canvas.width, 0);
    this.ctx.scale(-1, 1);
    this.ctx.drawImage(src, 0, 0);
    this.ctx.restore();

    this.pushUndoState();
  }

  applyCrop() {
    if (!this.pendingCrop || this.pendingCrop.w < 4 || this.pendingCrop.h < 4) return;
    // Restore clean image before the dashed crop guide was drawn
    if (this.snapshotBeforeDrag) {
      this.ctx.putImageData(this.snapshotBeforeDrag, 0, 0);
    }
    const { x, y, w, h } = this.pendingCrop;
    const cw = Math.max(1, Math.round(w));
    const ch = Math.max(1, Math.round(h));
    const cx = Math.max(0, Math.min(this.canvas.width - cw, Math.round(x)));
    const cy = Math.max(0, Math.min(this.canvas.height - ch, Math.round(y)));

    const out = document.createElement("canvas");
    out.width = cw;
    out.height = ch;
    out.getContext("2d").drawImage(this.canvas, cx, cy, cw, ch, 0, 0, cw, ch);

    this.canvas.width = cw;
    this.canvas.height = ch;
    this.ctx.drawImage(out, 0, 0);
    this.pendingCrop = null;
    this.snapshotBeforeDrag = null;
    document.getElementById("btnEdApplyCrop").disabled = true;

    this.pushUndoState();
    this.updateDimensionsUI();
  }

  applyResize() {
    const nw = Number(document.getElementById("edResizeW").value);
    const nh = Number(document.getElementById("edResizeH").value);
    if (!nw || !nh || nw < 16 || nh < 16 || nw > 12000 || nh > 40000) {
      showToast("Resize dimensions must be between 16px and 12000x40000px.", "warning");
      return;
    }
    const tmp = document.createElement("canvas");
    tmp.width = nw;
    tmp.height = nh;
    const tctx = tmp.getContext("2d");
    tctx.imageSmoothingEnabled = true;
    tctx.imageSmoothingQuality = "high";
    tctx.drawImage(this.canvas, 0, 0, nw, nh);

    this.canvas.width = nw;
    this.canvas.height = nh;
    this.ctx.drawImage(tmp, 0, 0);
    this.pushUndoState();
    this.updateDimensionsUI();
  }

  commitCleanCanvasBeforeExport() {
    if (this.pendingCrop && this.snapshotBeforeDrag) {
      this.ctx.putImageData(this.snapshotBeforeDrag, 0, 0);
      this.pendingCrop = null;
      this.snapshotBeforeDrag = null;
      document.getElementById("btnEdApplyCrop").disabled = true;
    }
  }

  async saveToServer(saveMode = "copy") {
    if (!this.screenshot?.id) return;
    if (saveMode === "overwrite") {
      const ok = await confirmAction(
        "Overwrite Original Screenshot?",
        "This will permanently replace the original stored image with your edited version."
      );
      if (!ok) return;
    }

    this.commitCleanCanvasBeforeExport();
    const blob = await new Promise((res) => this.canvas.toBlob(res, "image/png"));
    if (!blob) {
      showToast("Could not serialize edited canvas.", "error");
      return;
    }

    const fd = new FormData();
    const filename = document.getElementById("edSaveFilename").value.trim();
    fd.append("image", blob, `${filename || "edited"}.png`);
    fd.append("save_mode", saveMode);
    if (filename) fd.append("filename", filename);
    fd.append("image_format", "PNG");

    try {
      const saved = await apiFetch(`/api/screenshots/${this.screenshot.id}/edit/`, {
        method: "POST",
        body: fd,
      });
      this.onSaved(saved);
      showToast(
        saveMode === "overwrite"
          ? "Original screenshot updated."
          : "Saved as new edited screenshot (original preserved)!",
        "success"
      );
      this.close();
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  downloadEdited() {
    this.commitCleanCanvasBeforeExport();
    const filename = document.getElementById("edSaveFilename").value.trim() || "edited-screenshot";
    this.canvas.toBlob((blob) => {
      if (!blob) return;
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `${filename}.png`;
      a.click();
      setTimeout(() => URL.revokeObjectURL(url), 1200);
      showToast(`Downloaded ${filename}.png`, "success");
    }, "image/png");
  }

  bindEvents() {
    document.getElementById("btnEditorClose").addEventListener("click", () => this.close());
    document.getElementById("btnEdUndo").addEventListener("click", () => this.undo());
    document.getElementById("btnEdRedo").addEventListener("click", () => this.redo());
    document.getElementById("btnEdReset").addEventListener("click", () => this.resetOriginal());
    document.getElementById("btnEdRotateLeft").addEventListener("click", () => this.rotate90(false));
    document.getElementById("btnEdRotateRight").addEventListener("click", () => this.rotate90(true));
    document.getElementById("btnEdFlipH").addEventListener("click", () => this.flipHorizontal());
    document.getElementById("btnEdApplyCrop").addEventListener("click", () => this.applyCrop());
    document.getElementById("btnEdApplyResize").addEventListener("click", () => this.applyResize());
    document.getElementById("btnEdSaveCopy").addEventListener("click", () => this.saveToServer("copy"));
    document.getElementById("btnEdSaveOverwrite").addEventListener("click", () => this.saveToServer("overwrite"));
    document.getElementById("btnEdDownload").addEventListener("click", () => this.downloadEdited());

    document.getElementById("edSizeInput").addEventListener("input", (e) => {
      document.getElementById("edSizeVal").textContent = e.target.value;
    });

    const rwInput = document.getElementById("edResizeW");
    const rhInput = document.getElementById("edResizeH");
    rwInput.addEventListener("input", () => {
      if (document.getElementById("edLockAspect").checked && this.canvas.width > 0) {
        const ratio = this.canvas.height / this.canvas.width;
        rhInput.value = Math.max(16, Math.round(Number(rwInput.value) * ratio));
      }
    });
    rhInput.addEventListener("input", () => {
      if (document.getElementById("edLockAspect").checked && this.canvas.height > 0) {
        const ratio = this.canvas.width / this.canvas.height;
        rwInput.value = Math.max(16, Math.round(Number(rhInput.value) * ratio));
      }
    });

    document.querySelectorAll(".editor-tools-rail .tool-btn[data-tool]").forEach((btn) => {
      btn.addEventListener("click", () => {
        this.commitCleanCanvasBeforeExport();
        document.querySelectorAll(".editor-tools-rail .tool-btn").forEach((b) => b.classList.remove("active"));
        btn.classList.add("active");
        this.activeTool = btn.dataset.tool;
        document.getElementById("edTextControls").classList.toggle("hidden", this.activeTool !== "text");
        document.getElementById("edCropControls").classList.toggle("hidden", this.activeTool !== "crop");
      });
    });

    this.canvas.addEventListener("pointerdown", (e) => {
      e.preventDefault();
      this.canvas.setPointerCapture(e.pointerId);
      const pt = this.getCanvasCoords(e);
      const color = document.getElementById("edColorInput").value;

      if (this.activeTool === "text") {
        const txt = document.getElementById("edTextInput").value.trim() || "Note";
        const fontSize = Math.max(12, Number(document.getElementById("edFontSizeInput").value) || 24);
        this.ctx.save();
        this.ctx.font = `700 ${fontSize}px -apple-system, BlinkMacSystemFont, Inter, sans-serif`;
        this.ctx.fillStyle = color;
        this.ctx.fillText(txt, pt.x, pt.y);
        this.ctx.restore();
        this.pushUndoState();
        return;
      }

      this.commitCleanCanvasBeforeExport();
      this.isDrawing = true;
      this.startPt = pt;
      this.currentPt = pt;
      this.snapshotBeforeDrag = this.ctx.getImageData(0, 0, this.canvas.width, this.canvas.height);
      this.freehandPts = [pt];
    });

    this.canvas.addEventListener("pointermove", (e) => {
      if (!this.isDrawing) return;
      this.currentPt = this.getCanvasCoords(e);
      const color = document.getElementById("edColorInput").value;
      const strokeW = Math.max(2, Number(document.getElementById("edSizeInput").value) || 4);

      this.ctx.putImageData(this.snapshotBeforeDrag, 0, 0);

      const x = Math.min(this.startPt.x, this.currentPt.x);
      const y = Math.min(this.startPt.y, this.currentPt.y);
      const w = Math.abs(this.currentPt.x - this.startPt.x);
      const h = Math.abs(this.currentPt.y - this.startPt.y);

      if (this.activeTool === "crop") {
        this.ctx.save();
        this.ctx.strokeStyle = "#38bdf8";
        this.ctx.lineWidth = Math.max(2, Math.round(this.canvas.width / 450));
        this.ctx.setLineDash([8, 6]);
        this.ctx.strokeRect(x, y, w, h);
        this.ctx.restore();
      } else if (this.activeTool === "rect") {
        this.ctx.save();
        this.ctx.strokeStyle = color;
        this.ctx.lineWidth = strokeW;
        this.ctx.strokeRect(x, y, w, h);
        this.ctx.restore();
      } else if (this.activeTool === "arrow") {
        this.drawArrow(this.ctx, this.startPt.x, this.startPt.y, this.currentPt.x, this.currentPt.y, color, strokeW);
      } else if (this.activeTool === "pen") {
        this.freehandPts.push(this.currentPt);
        this.ctx.save();
        this.ctx.strokeStyle = color;
        this.ctx.lineWidth = strokeW;
        this.ctx.lineCap = "round";
        this.ctx.lineJoin = "round";
        this.ctx.beginPath();
        this.ctx.moveTo(this.freehandPts[0].x, this.freehandPts[0].y);
        for (let i = 1; i < this.freehandPts.length; i++) {
          this.ctx.lineTo(this.freehandPts[i].x, this.freehandPts[i].y);
        }
        this.ctx.stroke();
        this.ctx.restore();
      } else if (this.activeTool === "blur") {
        this.ctx.save();
        this.ctx.strokeStyle = "#f59e0b";
        this.ctx.lineWidth = 2;
        this.ctx.setLineDash([5, 4]);
        this.ctx.strokeRect(x, y, w, h);
        this.ctx.restore();
      }
    });

    this.canvas.addEventListener("pointerup", () => {
      if (!this.isDrawing) return;
      this.isDrawing = false;

      const x = Math.min(this.startPt.x, this.currentPt.x);
      const y = Math.min(this.startPt.y, this.currentPt.y);
      const w = Math.abs(this.currentPt.x - this.startPt.x);
      const h = Math.abs(this.currentPt.y - this.startPt.y);

      if (this.activeTool === "crop") {
        if (w >= 8 && h >= 8) {
          this.pendingCrop = { x, y, w, h };
          document.getElementById("btnEdApplyCrop").disabled = false;
        } else {
          this.ctx.putImageData(this.snapshotBeforeDrag, 0, 0);
          this.snapshotBeforeDrag = null;
        }
        return;
      }

      if (this.activeTool === "blur") {
        this.ctx.putImageData(this.snapshotBeforeDrag, 0, 0);
        this.snapshotBeforeDrag = null;
        if (w >= 6 && h >= 6) {
          this.applyBlurRegion(x, y, w, h);
          this.pushUndoState();
        }
        return;
      }

      this.snapshotBeforeDrag = null;
      if (w >= 3 || h >= 3 || this.activeTool === "pen") {
        this.pushUndoState();
      }
    });
  }
}
