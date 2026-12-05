/**
 * Shared math helpers for calculating non-overlapping scroll positions and
 * exact pixel placement when stitching Chrome tab captures.
 */

export function computeNextScrollY(currentY, clientHeight, totalHeight, maxScrollPx, overlapRatio = 0.1) {
  const safeClientH = Math.max(100, Number(clientHeight) || 800);
  const step = Math.max(150, Math.floor(safeClientH * (1 - overlapRatio)));
  const maxAllowedBottom = Math.min(totalHeight, maxScrollPx + safeClientH);
  const maxScrollY = Math.max(0, maxAllowedBottom - safeClientH);
  const nextY = Math.min(currentY + step, maxScrollY);
  return nextY <= currentY ? currentY : nextY;
}

export function dedupeAndSortManualTiles(tiles, minDeltaPx = 4) {
  if (!Array.isArray(tiles) || tiles.length === 0) return [];
  const indexed = tiles.map((t, idx) => ({ ...t, _idx: idx, scrollY: Math.max(0, Number(t.scrollY) || 0) }));
  indexed.sort((a, b) => (a.scrollY !== b.scrollY ? a.scrollY - b.scrollY : a._idx - b._idx));

  const deduped = [];
  for (const item of indexed) {
    const prev = deduped[deduped.length - 1];
    if (prev && Math.abs(item.scrollY - prev.scrollY) <= minDeltaPx) {
      // Keep the most recently captured view for this scroll offset
      if (item._idx > prev._idx) {
        deduped[deduped.length - 1] = item;
      }
    } else {
      deduped.push(item);
    }
  }
  return deduped;
}

export function computeManualDrawRegion({
  scrollY,
  dpr = 1,
  tileHeightPx,
  prevCanvasBottomPx = 0,
  prevCoveredWorldPx = -1,
  maxCanvasHeight = 32000,
  dividerPx = 4,
}) {
  const worldTop = Math.max(0, Math.round(scrollY * dpr));
  if (prevCanvasBottomPx >= maxCanvasHeight) {
    return { skip: true, truncated: true };
  }

  if (prevCanvasBottomPx === 0 || prevCoveredWorldPx < 0) {
    const drawHeight = Math.min(tileHeightPx, maxCanvasHeight);
    return {
      skip: false,
      truncated: tileHeightPx > maxCanvasHeight,
      srcY: 0,
      drawY: 0,
      drawHeight,
      addDivider: false,
      dividerY: 0,
      nextCanvasBottomPx: drawHeight,
      nextCoveredWorldPx: worldTop + drawHeight,
    };
  }

  let srcY = 0;
  let drawY = prevCanvasBottomPx;
  let addDivider = false;
  let dividerY = 0;

  if (worldTop < prevCoveredWorldPx) {
    const overlapPx = prevCoveredWorldPx - worldTop;
    if (overlapPx >= tileHeightPx) {
      return { skip: true, truncated: false };
    }
    srcY = overlapPx;
  } else if (worldTop - prevCoveredWorldPx > 2) {
    // Skipped gap caused by scrollbar drag or PageDown jump: compact instead of blank void
    addDivider = dividerPx > 0;
    dividerY = prevCanvasBottomPx;
    drawY = prevCanvasBottomPx + (addDivider ? dividerPx : 0);
  }

  const remaining = maxCanvasHeight - drawY;
  if (remaining <= 0) {
    return { skip: true, truncated: true };
  }
  const available = tileHeightPx - srcY;
  const drawHeight = Math.min(available, remaining);
  if (drawHeight <= 0) {
    return { skip: true, truncated: true };
  }

  return {
    skip: false,
    truncated: available > remaining,
    srcY,
    drawY,
    drawHeight,
    addDivider,
    dividerY,
    nextCanvasBottomPx: drawY + drawHeight,
    nextCoveredWorldPx: worldTop + srcY + drawHeight,
  };
}

export function computeTileDrawRegion({
  scrollY,
  dpr = 1,
  tileHeightPx,
  prevBottomPx = 0,
  maxCanvasHeight = 36000,
}) {
  const destY = Math.max(0, Math.round(scrollY * dpr));
  if (destY >= maxCanvasHeight) {
    return { skip: true, truncated: true };
  }

  let srcY = 0;
  let drawY = destY;
  if (prevBottomPx > 0 && destY < prevBottomPx) {
    const overlapPx = prevBottomPx - destY;
    if (overlapPx >= tileHeightPx) {
      return { skip: true, truncated: false };
    }
    srcY = overlapPx;
    drawY = prevBottomPx;
  }

  const remainingCanvas = maxCanvasHeight - drawY;
  const availableTile = tileHeightPx - srcY;
  const drawHeight = Math.min(availableTile, remainingCanvas);
  const truncated = availableTile > remainingCanvas;

  if (drawHeight <= 0) {
    return { skip: true, truncated: true };
  }

  return {
    skip: false,
    truncated,
    srcY,
    drawY,
    drawHeight,
    nextBottomPx: drawY + drawHeight,
  };
}
