import {
  computeManualDrawRegion,
  computeTileDrawRegion,
  dedupeAndSortManualTiles,
} from "./utils/stitcher_math.js";

const canvas = document.getElementById("stitchCanvas");
const ctx = canvas.getContext("2d", { alpha: false });

let stitchState = {
  width: 0,
  height: 0,
  maxHeight: 35000,
  prevBottomPx: 0,
  actualMaxBottom: 0,
  isPartial: false,
};

function loadImage(dataUrl) {
  return new Promise((resolve, reject) => {
    const img = new Image();
    img.onload = () => resolve(img);
    img.onerror = () => reject(new Error("Failed to decode captured tile image."));
    img.src = dataUrl;
  });
}

function ensureCanvasCapacity(neededHeight, width) {
  const clampedH = Math.min(stitchState.maxHeight, Math.max(canvas.height, neededHeight));
  if (canvas.width === width && canvas.height >= clampedH) {
    return;
  }
  const backup = document.createElement("canvas");
  backup.width = canvas.width || width;
  backup.height = canvas.height || 1;
  if (canvas.width > 0 && canvas.height > 0) {
    backup.getContext("2d").drawImage(canvas, 0, 0);
  }

  canvas.width = width;
  canvas.height = clampedH;
  ctx.fillStyle = "#ffffff";
  ctx.fillRect(0, 0, canvas.width, canvas.height);

  if (backup.width > 0 && backup.height > 0 && stitchState.actualMaxBottom > 0) {
    ctx.drawImage(backup, 0, 0);
  }
}

chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
  if (message?.target !== "offscreen") return false;

  (async () => {
    if (message.type === "INIT_STITCH") {
      const { width, estimatedHeight, maxHeight } = message;
      stitchState = {
        width: Math.max(1, Math.round(width)),
        height: Math.min(maxHeight || 35000, Math.max(1, Math.round(estimatedHeight))),
        maxHeight: maxHeight || 35000,
        prevBottomPx: 0,
        actualMaxBottom: 0,
        isPartial: false,
      };
      canvas.width = stitchState.width;
      canvas.height = stitchState.height;
      ctx.fillStyle = "#ffffff";
      ctx.fillRect(0, 0, canvas.width, canvas.height);
      sendResponse({ ok: true });
      return;
    }

    if (message.type === "ADD_TILE") {
      const { dataUrl, scrollY, dpr, cropRect } = message;
      const img = await loadImage(dataUrl);

      let sourceX = 0;
      let sourceY = 0;
      let sourceW = img.width;
      let sourceH = img.height;

      if (cropRect) {
        sourceX = Math.max(0, Math.round(cropRect.x * dpr));
        sourceY = Math.max(0, Math.round(cropRect.y * dpr));
        sourceW = Math.min(img.width - sourceX, Math.round(cropRect.width * dpr));
        sourceH = Math.min(img.height - sourceY, Math.round(cropRect.height * dpr));
      }

      if (stitchState.width !== sourceW && stitchState.actualMaxBottom === 0) {
        stitchState.width = sourceW;
        canvas.width = sourceW;
      }

      const region = computeTileDrawRegion({
        scrollY,
        dpr,
        tileHeightPx: sourceH,
        prevBottomPx: stitchState.prevBottomPx,
        maxCanvasHeight: stitchState.maxHeight,
      });

      if (region.truncated) {
        stitchState.isPartial = true;
      }
      if (region.skip) {
        sendResponse({ ok: true, truncated: region.truncated, bottomPx: stitchState.actualMaxBottom });
        return;
      }

      ensureCanvasCapacity(region.nextBottomPx, sourceW);
      ctx.drawImage(
        img,
        sourceX,
        sourceY + region.srcY,
        sourceW,
        region.drawHeight,
        0,
        region.drawY,
        sourceW,
        region.drawHeight
      );

      stitchState.prevBottomPx = region.nextBottomPx;
      stitchState.actualMaxBottom = Math.max(stitchState.actualMaxBottom, region.nextBottomPx);
      sendResponse({
        ok: true,
        truncated: region.truncated,
        bottomPx: stitchState.actualMaxBottom,
      });
      return;
    }

    if (message.type === "STITCH_MANUAL_FRAMES") {
      const sorted = dedupeAndSortManualTiles(message.frames || [], 4);
      if (!sorted.length) {
        sendResponse({ ok: false, error: "No captured views to stitch." });
        return;
      }
      const maxHeight = Math.min(32000, Number(message.maxHeight) || 32000);
      let canvasBottom = 0;
      let coveredWorld = -1;
      let isPartial = false;
      let outW = 0;

      // Initialize canvas using first decoded image width
      const firstImg = await loadImage(sorted[0].dataUrl);
      const firstCrop = sorted[0].cropRect;
      const firstDpr = sorted[0].dpr || 1;
      outW = firstCrop
        ? Math.max(1, Math.round(firstCrop.width * firstDpr))
        : firstImg.width;
      const estH = Math.min(
        maxHeight,
        Math.max(firstImg.height, sorted.length * firstImg.height)
      );

      stitchState = {
        width: outW,
        height: estH,
        maxHeight,
        prevBottomPx: 0,
        actualMaxBottom: 0,
        isPartial: false,
      };
      canvas.width = outW;
      canvas.height = estH;
      ctx.fillStyle = "#ffffff";
      ctx.fillRect(0, 0, canvas.width, canvas.height);

      for (let idx = 0; idx < sorted.length; idx += 1) {
        const frame = sorted[idx];
        const img = idx === 0 ? firstImg : await loadImage(frame.dataUrl);
        const dpr = frame.dpr || 1;
        let sourceX = 0;
        let sourceY = 0;
        let sourceW = img.width;
        let sourceH = img.height;

        if (frame.cropRect) {
          sourceX = Math.max(0, Math.round(frame.cropRect.x * dpr));
          sourceY = Math.max(0, Math.round(frame.cropRect.y * dpr));
          sourceW = Math.max(1, Math.min(img.width - sourceX, Math.round(frame.cropRect.width * dpr)));
          sourceH = Math.max(1, Math.min(img.height - sourceY, Math.round(frame.cropRect.height * dpr)));
        }

        const region = computeManualDrawRegion({
          scrollY: frame.scrollY,
          dpr,
          tileHeightPx: sourceH,
          prevCanvasBottomPx: canvasBottom,
          prevCoveredWorldPx: coveredWorld,
          maxCanvasHeight: maxHeight,
          dividerPx: 4,
        });

        if (region.truncated) isPartial = true;
        if (region.skip) continue;

        let adjustedSrcY = region.srcY;
        let adjustedDrawH = region.drawHeight;

        // Refine contiguous overlap alignment (+-8px) against previous canvas tail
        if (
          !region.addDivider &&
          region.srcY > 14 &&
          canvasBottom >= 24 &&
          region.drawHeight > 32 &&
          outW >= 20
        ) {
          const bandH = Math.min(20, Math.floor(region.srcY / 2), canvasBottom - 2);
          if (bandH >= 6) {
            const sampleW = Math.min(outW, 320);
            const sampleX = Math.floor((outW - sampleW) / 2);
            const refData = ctx.getImageData(sampleX, canvasBottom - bandH, sampleW, bandH).data;

            const tmpCanvas = document.createElement("canvas");
            tmpCanvas.width = sampleW;
            tmpCanvas.height = Math.min(sourceH, region.srcY + 12);
            const tmpCtx = tmpCanvas.getContext("2d", { willReadFrequently: true });
            tmpCtx.drawImage(
              img,
              sourceX + sampleX,
              sourceY,
              sampleW,
              tmpCanvas.height,
              0,
              0,
              sampleW,
              tmpCanvas.height
            );

            let bestShift = 0;
            let bestErr = Infinity;
            for (let shift = -8; shift <= 8; shift += 1) {
              const candTop = region.srcY - bandH + shift;
              if (candTop < 0 || candTop + bandH > tmpCanvas.height) continue;
              const candData = tmpCtx.getImageData(0, candTop, sampleW, bandH).data;
              let sumErr = 0;
              for (let p = 0; p < refData.length; p += 16) {
                sumErr +=
                  Math.abs(refData[p] - candData[p]) +
                  Math.abs(refData[p + 1] - candData[p + 1]) +
                  Math.abs(refData[p + 2] - candData[p + 2]);
              }
              if (sumErr < bestErr) {
                bestErr = sumErr;
                bestShift = shift;
              }
            }
            if (bestShift !== 0 && bestErr < Infinity) {
              const refinedSrcY = Math.max(0, Math.min(sourceH - 8, region.srcY + bestShift));
              adjustedSrcY = refinedSrcY;
              adjustedDrawH = Math.min(sourceH - adjustedSrcY, maxHeight - region.drawY);
            }
          }
        }

        const nextBottom = region.drawY + adjustedDrawH;
        stitchState.actualMaxBottom = canvasBottom;
        ensureCanvasCapacity(nextBottom, outW);

        if (region.addDivider) {
          ctx.fillStyle = "#334155";
          ctx.fillRect(0, region.dividerY, outW, region.drawY - region.dividerY);
        }

        ctx.drawImage(
          img,
          sourceX,
          sourceY + adjustedSrcY,
          Math.min(sourceW, outW),
          adjustedDrawH,
          0,
          region.drawY,
          Math.min(sourceW, outW),
          adjustedDrawH
        );

        canvasBottom = nextBottom;
        coveredWorld = Math.max(coveredWorld, Math.round(frame.scrollY * dpr) + sourceH);
        stitchState.actualMaxBottom = canvasBottom;
      }

      const finalH = Math.max(1, canvasBottom);
      const outCanvas = document.createElement("canvas");
      outCanvas.width = outW;
      outCanvas.height = finalH;
      outCanvas.getContext("2d").drawImage(canvas, 0, 0, outW, finalH, 0, 0, outW, finalH);
      sendResponse({
        ok: true,
        dataUrl: outCanvas.toDataURL("image/png"),
        width: outCanvas.width,
        height: outCanvas.height,
        isPartial,
      });
      return;
    }

    if (message.type === "FINALIZE_STITCH") {
      const finalH = Math.max(1, stitchState.actualMaxBottom || canvas.height);
      const outCanvas = document.createElement("canvas");
      outCanvas.width = canvas.width;
      outCanvas.height = finalH;
      outCanvas.getContext("2d").drawImage(
        canvas,
        0,
        0,
        canvas.width,
        finalH,
        0,
        0,
        canvas.width,
        finalH
      );
      const dataUrl = outCanvas.toDataURL("image/png");
      sendResponse({
        ok: true,
        dataUrl,
        width: outCanvas.width,
        height: outCanvas.height,
        isPartial: stitchState.isPartial,
      });
      return;
    }

    if (message.type === "CROP_IMAGE") {
      const { dataUrl, rect, dpr } = message;
      const img = await loadImage(dataUrl);
      const scale = dpr || 1;
      const sx = Math.max(0, Math.round(rect.x * scale));
      const sy = Math.max(0, Math.round(rect.y * scale));
      const sw = Math.max(1, Math.min(img.width - sx, Math.round(rect.width * scale)));
      const sh = Math.max(1, Math.min(img.height - sy, Math.round(rect.height * scale)));

      const outCanvas = document.createElement("canvas");
      outCanvas.width = sw;
      outCanvas.height = sh;
      outCanvas.getContext("2d").drawImage(img, sx, sy, sw, sh, 0, 0, sw, sh);
      sendResponse({
        ok: true,
        dataUrl: outCanvas.toDataURL("image/png"),
        width: sw,
        height: sh,
      });
      return;
    }

    sendResponse({ ok: false, error: "Unknown offscreen command." });
  })().catch((err) => {
    sendResponse({ ok: false, error: err?.message || String(err) });
  });

  return true;
});
