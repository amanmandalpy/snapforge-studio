/**
 * Mode 3: Interactive Rectangular Area Selector.
 * Supports drag-to-create, move, 8-point resize, touch PointerEvents,
 * live W x H px badge, Confirm, and Cancel.
 */

export function openAreaSelector(sourceDrawable) {
  return new Promise((resolve) => {
    const modal = document.getElementById("areaSelectorModal");
    const canvas = document.getElementById("areaBackdropCanvas");
    const wrap = document.getElementById("areaCanvasWrap");
    const selEl = document.getElementById("areaSelRect");
    const dimsBadge = document.getElementById("areaDimsBadge");
    const dimsHeader = document.getElementById("areaDimsHeader");
    const btnConfirm = document.getElementById("btnAreaConfirm");
    const btnSelectFull = document.getElementById("btnAreaSelectFull");
    const btnCopyFull = document.getElementById("btnAreaCopyFull");
    const btnCancel = document.getElementById("btnAreaCancel");
    const btnZoomFit = document.getElementById("btnAreaZoomFit");
    const btnZoom100 = document.getElementById("btnAreaZoom100");
    const btnZoom200 = document.getElementById("btnAreaZoom200");
    const zoomReadout = document.getElementById("areaZoomReadout");
    const copyModeSel = document.getElementById("areaCopyModeSelect");

    const nativeW = sourceDrawable.naturalWidth || sourceDrawable.width;
    const nativeH = sourceDrawable.naturalHeight || sourceDrawable.height;

    canvas.width = nativeW;
    canvas.height = nativeH;
    canvas.style.width = "";
    wrap.classList.remove("area-zoom-custom");
    if (zoomReadout) zoomReadout.textContent = "Fit";
    const ctx = canvas.getContext("2d");
    ctx.drawImage(sourceDrawable, 0, 0, nativeW, nativeH);

    function setAreaZoom(modeOrScale) {
      if (modeOrScale === "fit") {
        wrap.classList.remove("area-zoom-custom");
        canvas.style.width = "";
        if (zoomReadout) zoomReadout.textContent = "Fit";
      } else {
        const s = Number(modeOrScale) || 1.0;
        wrap.classList.add("area-zoom-custom");
        canvas.style.width = `${Math.round(nativeW * s)}px`;
        if (zoomReadout) zoomReadout.textContent = `${Math.round(s * 100)}%`;
      }
      requestAnimationFrame(renderRect);
    }

    // Selection stored in NATIVE image pixels
    let rect = { x: 0, y: 0, width: 0, height: 0 };
    let interaction = null; // 'create' | 'move' | 'resize'
    let resizeDir = "";
    let startPt = { x: 0, y: 0 };
    let origRect = null;

    modal.classList.remove("hidden");

    function getScale() {
      const displayRect = canvas.getBoundingClientRect();
      return {
        scaleX: nativeW / Math.max(1, displayRect.width),
        scaleY: nativeH / Math.max(1, displayRect.height),
        displayRect,
      };
    }

    function clientToNative(clientX, clientY) {
      const { scaleX, scaleY, displayRect } = getScale();
      return {
        x: Math.max(0, Math.min(nativeW, (clientX - displayRect.left) * scaleX)),
        y: Math.max(0, Math.min(nativeH, (clientY - displayRect.top) * scaleY)),
      };
    }

    function renderRect() {
      if (rect.width < 4 || rect.height < 4) {
        selEl.classList.add("hidden");
        btnConfirm.disabled = true;
        dimsHeader.textContent = "0 × 0 px";
        return;
      }
      const { scaleX, scaleY } = getScale();
      selEl.classList.remove("hidden");
      selEl.style.left = `${rect.x / scaleX}px`;
      selEl.style.top = `${rect.y / scaleY}px`;
      selEl.style.width = `${rect.width / scaleX}px`;
      selEl.style.height = `${rect.height / scaleY}px`;

      const label = `${Math.round(rect.width)} × ${Math.round(rect.height)} px`;
      dimsBadge.textContent = label;
      dimsHeader.textContent = label;
      btnConfirm.disabled = false;
    }

    function teardown(result) {
      window.removeEventListener("keydown", onKey);
      wrap.removeEventListener("pointerdown", onDown);
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
      btnConfirm.removeEventListener("click", onConfirm);
      btnSelectFull?.removeEventListener("click", onSelectFull);
      btnCopyFull?.removeEventListener("click", onCopyFull);
      btnCancel.removeEventListener("click", onCancel);
      btnZoomFit?.removeEventListener("click", onAreaZoomFit);
      btnZoom100?.removeEventListener("click", onAreaZoom100);
      btnZoom200?.removeEventListener("click", onAreaZoom200);
      canvas.style.width = "";
      wrap.classList.remove("area-zoom-custom");
      modal.classList.add("hidden");
      selEl.classList.add("hidden");
      resolve(result);
    }
    const onAreaZoomFit = () => setAreaZoom("fit");
    const onAreaZoom100 = () => setAreaZoom(1.0);
    const onAreaZoom200 = () => setAreaZoom(2.0);

    function exportFullDirect() {
      return new Promise((resBlob, rejBlob) => {
        canvas.toBlob(
          (b) => (b ? resBlob(b) : rejBlob(new Error("Full-page PNG export failed."))),
          "image/png"
        );
      });
    }

    function compactHorizontalBlankBands(srcX, srcY, srcW, srcH, srcCtx) {
      if (srcW < 420 || srcH < 80) {
        return [{ sx: srcX, sw: srcW }];
      }
      const data = srcCtx.getImageData(srcX, srcY, srcW, srcH).data;
      const flat = new Uint8Array(srcW);
      for (let x = 1; x < srcW - 1; x++) {
        let isFlat = true;
        const xOff = x * 4;
        const pOff = (x - 1) * 4;
        for (let y = 0; y < srcH; y += 2) {
          const row = y * srcW * 4;
          const diff =
            Math.abs(data[row + xOff] - data[row + pOff]) +
            Math.abs(data[row + xOff + 1] - data[row + pOff + 1]) +
            Math.abs(data[row + xOff + 2] - data[row + pOff + 2]);
          if (diff > 10) {
            isFlat = false;
            break;
          }
        }
        flat[x] = isFlat ? 1 : 0;
      }

      // Collapse horizontal blank bands >= 90px wide down to 24px breathing margin
      const segments = [];
      let curStart = 0;
      let x = 0;
      while (x < srcW) {
        if (!flat[x]) {
          x++;
          continue;
        }
        const runStart = x;
        while (x < srcW && flat[x]) x++;
        const runLen = x - runStart;
        if (runLen >= 90) {
          const leftEnd = runStart + 12;
          if (leftEnd > curStart) {
            segments.push({ sx: srcX + curStart, sw: leftEnd - curStart });
          }
          curStart = x - 12;
        }
      }
      if (curStart < srcW) {
        segments.push({ sx: srcX + curStart, sw: srcW - curStart });
      }
      const totalKept = segments.reduce((acc, s) => acc + s.sw, 0);
      if (totalKept < Math.min(srcW, 320) || srcW - totalKept < 60) {
        return [{ sx: srcX, sw: srcW }];
      }
      return segments;
    }

    function exportClipboardWidescreenBlob({ fitWidth = 0 } = {}) {
      if (nativeH <= Math.round(nativeW * 1.8)) {
        return exportFullDirect().then((blob) => ({ blob, outW: nativeW, outH: nativeH }));
      }

      // Probe middle band width after stripping empty horizontal blank regions (e.g. wide Windows Settings dead space)
      const probeY = Math.min(nativeH - 120, Math.floor(nativeH * 0.35));
      const probeSegs = compactHorizontalBlankBands(0, probeY, nativeW, Math.min(600, nativeH - probeY), ctx);
      const estColW = probeSegs.reduce((s, seg) => s + seg.sw, 0) || nativeW;

      // Choose column count [2..5] targeting ~2048px native HD sweet-spot at 1:1 pixel resolution
      // so text remains razor-sharp at 100%-350%+ zoom with minimal browser/ChatGPT rescaling.
      let bestCols = 3;
      let bestScore = Infinity;
      for (let cols = 2; cols <= 5; cols++) {
        const candW = cols * estColW;
        const candH = Math.ceil(nativeH / cols);
        if (candW > 18000 || candH > 18000) continue;
        const excessPenalty = Math.max(0, candW - 2200) * 1.2 + Math.max(0, candH - 2048) * 1.2;
        const portraitPenalty = candH > candW ? (candH - candW) * 0.6 : 0;
        const tooWidePenalty = candW > candH * 2.4 ? (candW - candH * 2.4) * 0.5 : 0;
        const score = excessPenalty + portraitPenalty + tooWidePenalty;
        if (score < bestScore) {
          bestScore = score;
          bestCols = cols;
        }
      }

      const cols = bestCols;
      const overlap = Math.min(56, Math.max(20, Math.floor(nativeH / 50)));
      const stepH = Math.ceil(nativeH / cols);
      const sliceH = Math.min(nativeH, stepH + overlap);

      const slices = [];
      for (let c = 0; c < cols; c++) {
        const y0 = Math.max(0, c * stepH - (c > 0 ? overlap : 0));
        const y1 = Math.min(nativeH, y0 + sliceH);
        const h = y1 - y0;
        if (h <= 0) break;
        const segs = compactHorizontalBlankBands(0, y0, nativeW, h, ctx);
        const w = segs.reduce((s, seg) => s + seg.sw, 0);
        slices.push({ y0, h, segs, w });
      }

      const pad = 10;
      const gap = 10;
      const headerH = 28;
      const rawOutW = slices.reduce((s, sl) => s + sl.w, 0) + pad * 2 + (slices.length - 1) * gap;
      const rawOutH = Math.max(...slices.map((s) => s.h)) + headerH + pad * 2;
      if (rawOutW > 30000 || rawOutH > 30000) {
        return exportFullDirect().then((blob) => ({ blob, outW: nativeW, outH: nativeH }));
      }

      const sample = ctx.getImageData(0, 0, Math.min(nativeW, 48), Math.min(nativeH, 48)).data;
      let sum = 0;
      for (let i = 0; i < sample.length; i += 4) {
        sum += (sample[i] + sample[i + 1] + sample[i + 2]) / 3;
      }
      const isDark = sum / Math.max(1, sample.length / 4) < 128;
      const bg = isDark ? "#0f172a" : "#f1f5f9";
      const badgeBg = isDark ? "#1e293b" : "#e2e8f0";
      const border = isDark ? "#475569" : "#cbd5e1";
      const text = isDark ? "#f8fafc" : "#0f172a";

      // Preserve 100% original 1:1 HD pixels (ZERO downscaling!) so zooming stays razor-sharp
      const gridCanvas = document.createElement("canvas");
      gridCanvas.width = rawOutW;
      gridCanvas.height = rawOutH;
      const gctx = gridCanvas.getContext("2d", { alpha: false });
      gctx.fillStyle = bg;
      gctx.fillRect(0, 0, rawOutW, rawOutH);
      gctx.font = "600 16px system-ui, -apple-system, 'Segoe UI', sans-serif";
      gctx.textBaseline = "middle";

      let curX = pad;
      for (let c = 0; c < slices.length; c++) {
        const sl = slices[c];
        const dy = pad + headerH;

        gctx.fillStyle = badgeBg;
        gctx.fillRect(curX, pad, sl.w, headerH - 4);
        gctx.strokeStyle = border;
        gctx.lineWidth = 1;
        gctx.strokeRect(curX + 0.5, pad + 0.5, sl.w - 1, headerH - 5);
        gctx.fillStyle = text;
        gctx.fillText(`Part ${c + 1}/${slices.length}`, curX + 10, pad + (headerH - 4) / 2);

        let segDestX = curX;
        for (const seg of sl.segs) {
          gctx.drawImage(canvas, seg.sx, sl.y0, seg.sw, sl.h, segDestX, dy, seg.sw, sl.h);
          segDestX += seg.sw;
        }
        gctx.strokeRect(curX - 0.5, dy - 0.5, sl.w + 1, sl.h + 1);
        curX += sl.w + gap;
      }

      return new Promise((resBlob, rejBlob) => {
        if (fitWidth && fitWidth > 0 && rawOutW > fitWidth) {
          const targetW = fitWidth;
          const targetH = Math.max(1, Math.round((rawOutH * targetW) / rawOutW));
          const scaledCanvas = document.createElement("canvas");
          scaledCanvas.width = targetW;
          scaledCanvas.height = targetH;
          const sctx = scaledCanvas.getContext("2d", { alpha: false });
          sctx.imageSmoothingEnabled = true;
          sctx.imageSmoothingQuality = "high";
          sctx.drawImage(gridCanvas, 0, 0, targetW, targetH);
          scaledCanvas.toBlob(
            (b) => {
              gridCanvas.width = 0;
              gridCanvas.height = 0;
              scaledCanvas.width = 0;
              scaledCanvas.height = 0;
              if (b) resBlob({ blob: b, outW: targetW, outH: targetH });
              else rejBlob(new Error("Grid PNG export failed."));
            },
            "image/png"
          );
          return;
        }
        gridCanvas.toBlob(
          (b) => {
            gridCanvas.width = 0;
            gridCanvas.height = 0;
            if (b) resBlob({ blob: b, outW: rawOutW, outH: rawOutH });
            else rejBlob(new Error("Grid PNG export failed."));
          },
          "image/png"
        );
      });
    }

    function exportCrop(cx, cy, cw, ch, extra = {}) {
      const out = document.createElement("canvas");
      out.width = cw;
      out.height = ch;
      out.getContext("2d").drawImage(canvas, cx, cy, cw, ch, 0, 0, cw, ch);
      out.toBlob(
        (blob) => {
          teardown(blob ? { blob, width: cw, height: ch, ...extra } : null);
        },
        "image/png"
      );
    }

    function onConfirm() {
      if (rect.width < 4 || rect.height < 4) return;
      const cw = Math.max(1, Math.round(rect.width));
      const ch = Math.max(1, Math.round(rect.height));
      const cx = Math.max(0, Math.min(nativeW - cw, Math.round(rect.x)));
      const cy = Math.max(0, Math.min(nativeH - ch, Math.round(rect.y)));
      exportCrop(cx, cy, cw, ch, { fullPage: false, copyImmediately: false });
    }

    async function onSelectFull() {
      const blob = await exportFullDirect().catch(() => null);
      teardown(blob ? { blob, width: nativeW, height: nativeH, fullPage: true, copyImmediately: false } : null);
    }

    async function onCopyFull() {
      const copyMode = copyModeSel?.value || "composite";
      const rawSavePromise = exportFullDirect().catch(() => null);
      const packPromise =
        copyMode === "continuous"
          ? rawSavePromise.then((blob) => ({ blob, outW: nativeW, outH: nativeH }))
          : exportClipboardWidescreenBlob({ fitWidth: copyMode === "fit2048" ? 2048 : 0 });
      const copyBlobPromise = packPromise.then((res) => {
        if (!res?.blob) throw new Error("Could not encode PNG for clipboard.");
        return res.blob;
      });

      let copiedDirect = false;
      let copyError = "";
      try {
        if (!window.isSecureContext || !navigator.clipboard || typeof window.ClipboardItem === "undefined") {
          throw new Error("Clipboard image writing requires HTTPS/localhost.");
        }
        try {
          await navigator.clipboard.write([new ClipboardItem({ "image/png": copyBlobPromise })]);
          copiedDirect = true;
        } catch (_) {
          const resolvedBlob = await copyBlobPromise;
          await navigator.clipboard.write([new ClipboardItem({ "image/png": resolvedBlob })]);
          copiedDirect = true;
        }
      } catch (err) {
        copyError = err?.message || "Browser blocked clipboard write.";
      }

      const [finalBlob, wideMeta] = await Promise.all([
        rawSavePromise,
        packPromise.catch(() => ({ outW: nativeW, outH: nativeH })),
      ]);
      teardown(
        finalBlob
          ? {
              blob: finalBlob,
              width: nativeW,
              height: nativeH,
              clipboardWidth: wideMeta.outW,
              clipboardHeight: wideMeta.outH,
              fullPage: true,
              copyImmediately: true,
              copiedDirect,
              copyError,
            }
          : null
      );
    }

    function onCancel() {
      teardown(null);
    }

    function onKey(e) {
      if (e.key === "Escape") onCancel();
      if (e.key === "Enter" && rect.width >= 4 && rect.height >= 4) onConfirm();
    }

    function onDown(e) {
      e.preventDefault();
      const pt = clientToNative(e.clientX, e.clientY);
      startPt = pt;
      origRect = { ...rect };

      if (e.target.classList.contains("sel-handle")) {
        interaction = "resize";
        resizeDir = e.target.dataset.dir;
      } else if (e.target === selEl) {
        interaction = "move";
      } else {
        interaction = "create";
        rect = { x: pt.x, y: pt.y, width: 0, height: 0 };
        renderRect();
      }
    }

    function onMove(e) {
      if (!interaction) return;
      const pt = clientToNative(e.clientX, e.clientY);
      const dx = pt.x - startPt.x;
      const dy = pt.y - startPt.y;

      if (interaction === "create") {
        const x = Math.min(startPt.x, pt.x);
        const y = Math.min(startPt.y, pt.y);
        rect = {
          x,
          y,
          width: Math.abs(pt.x - startPt.x),
          height: Math.abs(pt.y - startPt.y),
        };
      } else if (interaction === "move") {
        rect.x = Math.max(0, Math.min(nativeW - origRect.width, origRect.x + dx));
        rect.y = Math.max(0, Math.min(nativeH - origRect.height, origRect.y + dy));
      } else if (interaction === "resize") {
        let { x, y, width, height } = origRect;
        if (resizeDir.includes("e")) width = Math.max(8, Math.min(nativeW - x, origRect.width + dx));
        if (resizeDir.includes("s")) height = Math.max(8, Math.min(nativeH - y, origRect.height + dy));
        if (resizeDir.includes("w")) {
          const nx = Math.max(0, Math.min(origRect.x + origRect.width - 8, origRect.x + dx));
          width = origRect.x + origRect.width - nx;
          x = nx;
        }
        if (resizeDir.includes("n")) {
          const ny = Math.max(0, Math.min(origRect.y + origRect.height - 8, origRect.y + dy));
          height = origRect.y + origRect.height - ny;
          y = ny;
        }
        rect = { x, y, width, height };
      }
      renderRect();
    }

    function onUp() {
      interaction = null;
    }

    window.addEventListener("keydown", onKey);
    wrap.addEventListener("pointerdown", onDown);
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp);
    btnConfirm.addEventListener("click", onConfirm);
    btnSelectFull?.addEventListener("click", onSelectFull);
    btnCopyFull?.addEventListener("click", onCopyFull);
    btnCancel.addEventListener("click", onCancel);
    btnZoomFit?.addEventListener("click", onAreaZoomFit);
    btnZoom100?.addEventListener("click", onAreaZoom100);
    btnZoom200?.addEventListener("click", onAreaZoom200);
  });
}
