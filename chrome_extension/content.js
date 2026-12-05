(() => {
  if (window.__snapforgeContentLoaded) return;
  window.__snapforgeContentLoaded = true;

  let savedScrollY = 0;
  let scrollTargetEl = null;
  let hudEl = null;
  let hudMode = "auto";
  let origScrollBehavior = "";
  let manualTrackingActive = false;
  let manualDebounceTimer = null;
  let suppressScrollUntil = 0;

  function detectScrollTarget() {
    const docEl = document.scrollingElement || document.documentElement;
    const winScrollH = Math.max(
      docEl ? docEl.scrollHeight : 0,
      document.body ? document.body.scrollHeight : 0,
      window.innerHeight
    );
    const winClientH = window.innerHeight || 900;
    const winDelta = Math.max(0, winScrollH - winClientH);
    const winScrollable = winDelta > 20;

    scrollTargetEl = null;
    let bestScore = 0;
    for (const el of document.querySelectorAll("main, section, div, article, ul, ol")) {
      if (el.id === "snapforge-ext-hud" || el.closest("#snapforge-ext-hud")) continue;
      const st = window.getComputedStyle(el);
      if (st.overflowY !== "auto" && st.overflowY !== "scroll" && st.overflowY !== "overlay") continue;
      const elDelta = el.scrollHeight - el.clientHeight;
      if (elDelta <= 80) continue;
      const rect = el.getBoundingClientRect();
      if (rect.width < window.innerWidth * 0.40 || rect.height < window.innerHeight * 0.40) continue;
      if (!winScrollable || elDelta > winDelta * 1.15) {
        const score = (rect.width * rect.height) + elDelta * 10;
        if (score > bestScore) {
          bestScore = score;
          scrollTargetEl = el;
        }
      }
    }

    if (scrollTargetEl) {
      const r = scrollTargetEl.getBoundingClientRect();
      const sY = Math.round(scrollTargetEl.scrollTop);
      const maxSY = Math.max(0, scrollTargetEl.scrollHeight - scrollTargetEl.clientHeight);
      return {
        mode: "element",
        containerLabel: `${scrollTargetEl.tagName.toLowerCase()}${scrollTargetEl.id ? "#" + scrollTargetEl.id : ""}`,
        scrollHeight: scrollTargetEl.scrollHeight,
        clientHeight: scrollTargetEl.clientHeight,
        scrollWidth: scrollTargetEl.scrollWidth,
        clientWidth: scrollTargetEl.clientWidth,
        scrollY: sY,
        maxScrollY: maxSY,
        isAtBottom: sY + scrollTargetEl.clientHeight >= scrollTargetEl.scrollHeight - 2,
        dpr: window.devicePixelRatio || 1,
        rect: { x: r.left, y: r.top, width: r.width, height: r.height },
      };
    }

    const sY = Math.round(window.scrollY || 0);
    const maxSY = Math.max(0, winScrollH - winClientH);
    return {
      mode: "window",
      containerLabel: "window",
      scrollHeight: winScrollH,
      clientHeight: winClientH,
      scrollWidth: docEl ? docEl.scrollWidth : window.innerWidth,
      clientWidth: window.innerWidth,
      scrollY: sY,
      maxScrollY: maxSY,
      isAtBottom: sY + winClientH >= winScrollH - 2,
      dpr: window.devicePixelRatio || 1,
      rect: null,
    };
  }

  async function hydrateImages(timeoutMs = 1500) {
    const imgs = Array.from(document.querySelectorAll("img"));
    const pending = [];
    for (const img of imgs) {
      const ds = img.getAttribute("data-src") || img.getAttribute("data-lazy-src");
      if (ds && (!img.getAttribute("src") || img.getAttribute("src").startsWith("data:image/gif"))) {
        img.setAttribute("src", ds);
      }
      if (img.getAttribute("loading") === "lazy") {
        img.setAttribute("loading", "eager");
      }
      if (!img.complete) {
        pending.push(
          new Promise((res) => {
            img.addEventListener("load", res, { once: true });
            img.addEventListener("error", res, { once: true });
          })
        );
      }
    }
    if (pending.length) {
      await Promise.race([Promise.all(pending), new Promise((r) => setTimeout(r, timeoutMs))]);
    }
    await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)));
  }

  function freezeSticky() {
    for (const el of document.querySelectorAll("*")) {
      if (el.id === "snapforge-ext-hud" || el.closest("#snapforge-ext-hud")) continue;
      if (el.dataset.sfSticky) continue;
      const st = window.getComputedStyle(el);
      if (st.position === "fixed") {
        el.dataset.sfSticky = "fixed";
        el.dataset.sfOrigVis = el.style.visibility || "";
        el.style.setProperty("visibility", "hidden", "important");
      } else if (st.position === "sticky") {
        el.dataset.sfSticky = "sticky";
        el.dataset.sfOrigPos = el.style.position || "";
        el.style.setProperty("position", "relative", "important");
      }
    }
  }

  function onManualScrollEvent() {
    if (!manualTrackingActive || Date.now() < suppressScrollUntil) return;
    if (manualDebounceTimer) clearTimeout(manualDebounceTimer);
    manualDebounceTimer = setTimeout(() => {
      if (!manualTrackingActive) return;
      const metrics = detectScrollTarget();
      chrome.runtime.sendMessage({ type: "MANUAL_SCROLL_EVENT", metrics });
    }, 220);
  }

  function startManualListeners() {
    if (manualTrackingActive) return;
    manualTrackingActive = true;
    document.addEventListener("scroll", onManualScrollEvent, true);
    window.addEventListener("scroll", onManualScrollEvent, { passive: true });
  }

  function stopManualListeners() {
    manualTrackingActive = false;
    if (manualDebounceTimer) {
      clearTimeout(manualDebounceTimer);
      manualDebounceTimer = null;
    }
    document.removeEventListener("scroll", onManualScrollEvent, true);
    window.removeEventListener("scroll", onManualScrollEvent);
  }

  function restoreStickyAndScroll() {
    stopManualListeners();
    document.querySelectorAll("[data-sf-sticky]").forEach((el) => {
      if (el.dataset.sfSticky === "fixed") {
        if (el.dataset.sfOrigVis) el.style.visibility = el.dataset.sfOrigVis;
        else el.style.removeProperty("visibility");
      } else if (el.dataset.sfSticky === "sticky") {
        if (el.dataset.sfOrigPos) el.style.position = el.dataset.sfOrigPos;
        else el.style.removeProperty("position");
      }
      delete el.dataset.sfSticky;
      delete el.dataset.sfOrigVis;
      delete el.dataset.sfOrigPos;
    });

    document.documentElement.style.scrollBehavior = origScrollBehavior;
    if (hudEl) {
      hudEl.remove();
      hudEl = null;
      hudMode = "auto";
    }
    if (scrollTargetEl) {
      scrollTargetEl.scrollTop = savedScrollY;
    } else {
      window.scrollTo({ top: savedScrollY, left: 0, behavior: "instant" });
    }
  }

  function ensureHud(mode = "auto") {
    if (hudEl && hudMode === mode) return hudEl;
    if (hudEl) {
      hudEl.remove();
      hudEl = null;
    }
    hudMode = mode;
    hudEl = document.createElement("div");
    hudEl.id = "snapforge-ext-hud";
    if (mode === "manual") {
      hudEl.classList.add("sf-manual-hud");
      hudEl.innerHTML = `
        <div class="sf-hud-title">
          <span>Manual Scroll Capture<span class="sf-bottom-pill" style="display:none;">At Bottom</span></span>
          <span class="sf-hud-pct">0%</span>
        </div>
        <div class="sf-hud-bar"><div class="sf-hud-fill" style="width:0%"></div></div>
        <div class="sf-hud-meta">Scroll with wheel, scrollbar, or PageDown...</div>
        <div class="sf-hud-actions">
          <button type="button" class="sf-btn-capture">Capture View</button>
          <button type="button" class="sf-btn-pause">Pause</button>
          <button type="button" class="sf-btn-reset">Reset</button>
          <button type="button" class="sf-btn-finish">Finish</button>
          <button type="button" class="sf-btn-cancel">Cancel</button>
        </div>
      `;
      hudEl.querySelector(".sf-btn-capture").addEventListener("click", () => {
        chrome.runtime.sendMessage({ type: "CAPTURE_CURRENT_VIEW" });
      });
      hudEl.querySelector(".sf-btn-reset").addEventListener("click", () => {
        chrome.runtime.sendMessage({ type: "RESET_CAPTURE" });
      });
      hudEl.querySelector(".sf-btn-finish").addEventListener("click", () => {
        chrome.runtime.sendMessage({ type: "FINISH_MANUAL_CAPTURE" });
      });
    } else {
      hudEl.innerHTML = `
        <div class="sf-hud-title">
          <span>SnapForge Capture</span>
          <span class="sf-hud-pct">0%</span>
        </div>
        <div class="sf-hud-bar"><div class="sf-hud-fill" style="width:0%"></div></div>
        <div class="sf-hud-meta">Initializing...</div>
        <div class="sf-hud-actions">
          <button type="button" class="sf-btn-pause">Pause</button>
          <button type="button" class="sf-btn-cancel">Cancel</button>
        </div>
      `;
    }
    hudEl.querySelector(".sf-btn-pause").addEventListener("click", () => {
      const btn = hudEl.querySelector(".sf-btn-pause");
      const isPaused = btn.dataset.paused === "1";
      chrome.runtime.sendMessage({ type: isPaused ? "RESUME_CAPTURE" : "PAUSE_CAPTURE" });
    });
    hudEl.querySelector(".sf-btn-cancel").addEventListener("click", () => {
      chrome.runtime.sendMessage({ type: "CANCEL_CAPTURE" });
    });
    document.documentElement.appendChild(hudEl);
    return hudEl;
  }

  function updateHud({ pct, text, paused, mode, isAtBottom }) {
    const el = ensureHud(mode || hudMode || "auto");
    el.querySelector(".sf-hud-pct").textContent = `${pct}%`;
    el.querySelector(".sf-hud-fill").style.width = `${pct}%`;
    el.querySelector(".sf-hud-meta").textContent = text;
    const pauseBtn = el.querySelector(".sf-btn-pause");
    pauseBtn.dataset.paused = paused ? "1" : "0";
    pauseBtn.textContent = paused ? "Resume" : "Pause";
    const bottomPill = el.querySelector(".sf-bottom-pill");
    if (bottomPill) {
      bottomPill.style.display = isAtBottom ? "inline-block" : "none";
    }
  }

  function startAreaSelection() {
    return new Promise((resolve) => {
      const existing = document.getElementById("snapforge-area-overlay");
      if (existing) existing.remove();

      const overlay = document.createElement("div");
      overlay.id = "snapforge-area-overlay";
      overlay.innerHTML = `
        <div id="snapforge-area-banner">Drag to select an area · Resize handles · Enter to capture · Esc to cancel</div>
        <div id="snapforge-area-box">
          <div id="snapforge-area-dims">0 × 0</div>
          <div class="sf-handle" data-dir="nw"></div>
          <div class="sf-handle" data-dir="n"></div>
          <div class="sf-handle" data-dir="ne"></div>
          <div class="sf-handle" data-dir="e"></div>
          <div class="sf-handle" data-dir="se"></div>
          <div class="sf-handle" data-dir="s"></div>
          <div class="sf-handle" data-dir="sw"></div>
          <div class="sf-handle" data-dir="w"></div>
          <div id="snapforge-area-toolbar">
            <button type="button" id="snapforge-area-cancel">Cancel</button>
            <button type="button" id="snapforge-area-confirm">Capture Area</button>
          </div>
        </div>
      `;
      document.documentElement.appendChild(overlay);

      const box = overlay.querySelector("#snapforge-area-box");
      const dims = overlay.querySelector("#snapforge-area-dims");
      const confirmBtn = overlay.querySelector("#snapforge-area-confirm");
      const cancelBtn = overlay.querySelector("#snapforge-area-cancel");

      let rect = { x: 0, y: 0, width: 0, height: 0 };
      let mode = null; // 'create' | 'move' | 'resize'
      let resizeDir = "";
      let startX = 0;
      let startY = 0;
      let origRect = null;

      function render() {
        if (rect.width < 2 || rect.height < 2) {
          box.style.display = "none";
          return;
        }
        box.style.display = "block";
        box.style.left = `${rect.x}px`;
        box.style.top = `${rect.y}px`;
        box.style.width = `${rect.width}px`;
        box.style.height = `${rect.height}px`;
        dims.textContent = `${Math.round(rect.width)} × ${Math.round(rect.height)} px`;
      }

      function cleanup(result) {
        window.removeEventListener("keydown", onKeyDown, true);
        overlay.remove();
        requestAnimationFrame(() => requestAnimationFrame(() => resolve(result)));
      }

      function onKeyDown(e) {
        if (e.key === "Escape") {
          e.preventDefault();
          cleanup({ cancelled: true });
        } else if (e.key === "Enter" && rect.width >= 8 && rect.height >= 8) {
          e.preventDefault();
          cleanup({ cancelled: false, rect, dpr: window.devicePixelRatio || 1 });
        }
      }
      window.addEventListener("keydown", onKeyDown, true);

      confirmBtn.addEventListener("pointerdown", (e) => e.stopPropagation());
      cancelBtn.addEventListener("pointerdown", (e) => e.stopPropagation());
      confirmBtn.addEventListener("click", () => {
        if (rect.width >= 4 && rect.height >= 4) {
          cleanup({ cancelled: false, rect, dpr: window.devicePixelRatio || 1 });
        }
      });
      cancelBtn.addEventListener("click", () => cleanup({ cancelled: true }));

      overlay.addEventListener("pointerdown", (e) => {
        if (e.target.closest("#snapforge-area-toolbar")) return;
        overlay.setPointerCapture(e.pointerId);
        startX = e.clientX;
        startY = e.clientY;
        origRect = { ...rect };

        if (e.target.classList.contains("sf-handle")) {
          mode = "resize";
          resizeDir = e.target.dataset.dir;
        } else if (e.target === box) {
          mode = "move";
        } else {
          mode = "create";
          rect = { x: startX, y: startY, width: 0, height: 0 };
          render();
        }
      });

      overlay.addEventListener("pointermove", (e) => {
        if (!mode) return;
        const dx = e.clientX - startX;
        const dy = e.clientY - startY;
        const maxW = window.innerWidth;
        const maxH = window.innerHeight;

        if (mode === "create") {
          const x = Math.max(0, Math.min(startX, e.clientX));
          const y = Math.max(0, Math.min(startY, e.clientY));
          const x2 = Math.min(maxW, Math.max(startX, e.clientX));
          const y2 = Math.min(maxH, Math.max(startY, e.clientY));
          rect = { x, y, width: x2 - x, height: y2 - y };
        } else if (mode === "move") {
          rect.x = Math.max(0, Math.min(maxW - origRect.width, origRect.x + dx));
          rect.y = Math.max(0, Math.min(maxH - origRect.height, origRect.y + dy));
        } else if (mode === "resize") {
          let { x, y, width, height } = origRect;
          if (resizeDir.includes("e")) width = Math.max(12, Math.min(maxW - x, origRect.width + dx));
          if (resizeDir.includes("s")) height = Math.max(12, Math.min(maxH - y, origRect.height + dy));
          if (resizeDir.includes("w")) {
            const nx = Math.max(0, Math.min(origRect.x + origRect.width - 12, origRect.x + dx));
            width = origRect.x + origRect.width - nx;
            x = nx;
          }
          if (resizeDir.includes("n")) {
            const ny = Math.max(0, Math.min(origRect.y + origRect.height - 12, origRect.y + dy));
            height = origRect.y + origRect.height - ny;
            y = ny;
          }
          rect = { x, y, width, height };
        }
        render();
      });

      overlay.addEventListener("pointerup", () => {
        mode = null;
      });
    });
  }

  chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
    (async () => {
      if (msg.type === "PING") {
        sendResponse({ ok: true });
        return;
      }
      if (msg.type === "PREPARE_CAPTURE") {
        const info = detectScrollTarget();
        savedScrollY = info.scrollY;
        origScrollBehavior = document.documentElement.style.scrollBehavior || "";
        document.documentElement.style.scrollBehavior = "auto";

        if (scrollTargetEl) scrollTargetEl.scrollTop = 0;
        else window.scrollTo({ top: 0, left: 0, behavior: "instant" });

        await hydrateImages(1500);
        const updated = detectScrollTarget();
        sendResponse({ ok: true, metrics: updated });
        return;
      }
      if (msg.type === "FREEZE_STICKY") {
        freezeSticky();
        sendResponse({ ok: true });
        return;
      }
      if (msg.type === "START_MANUAL_CAPTURE") {
        const info = detectScrollTarget();
        savedScrollY = info.scrollY;
        origScrollBehavior = document.documentElement.style.scrollBehavior || "";
        document.documentElement.style.scrollBehavior = "auto";
        if (msg.scrollToTop) {
          suppressScrollUntil = Date.now() + 50;
          if (scrollTargetEl) scrollTargetEl.scrollTop = 0;
          else window.scrollTo({ top: 0, left: 0, behavior: "instant" });
          await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)));
          suppressScrollUntil = 0;
        }
        await hydrateImages(1000);
        const updated = detectScrollTarget();
        startManualListeners();
        updateHud({
          pct: 0,
          text: `Manual scroll active (${updated.containerLabel})`,
          paused: false,
          mode: "manual",
          isAtBottom: updated.isAtBottom,
        });
        sendResponse({ ok: true, metrics: updated });
        return;
      }
      if (msg.type === "STOP_MANUAL_CAPTURE") {
        stopManualListeners();
        sendResponse({ ok: true });
        return;
      }
      if (msg.type === "GET_METRICS") {
        sendResponse({ ok: true, metrics: detectScrollTarget() });
        return;
      }
      if (msg.type === "SCROLL_TO") {
        if (msg.suppressEvent) suppressScrollUntil = Date.now() + 350;
        if (scrollTargetEl) {
          scrollTargetEl.scrollTop = msg.y;
          scrollTargetEl.dispatchEvent(new Event("scroll", { bubbles: true }));
        } else {
          window.scrollTo({ top: msg.y, left: 0, behavior: "instant" });
          window.dispatchEvent(new Event("scroll"));
        }
        await hydrateImages(1400);
        const updated = detectScrollTarget();
        sendResponse({ ok: true, metrics: updated });
        return;
      }
      if (msg.type === "HIDE_HUD") {
        if (hudEl) hudEl.style.display = "none";
        await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)));
        sendResponse({ ok: true });
        return;
      }
      if (msg.type === "SHOW_HUD") {
        if (hudEl) hudEl.style.display = "block";
        sendResponse({ ok: true });
        return;
      }
      if (msg.type === "UPDATE_HUD") {
        updateHud(msg);
        sendResponse({ ok: true });
        return;
      }
      if (msg.type === "RESTORE_PAGE") {
        restoreStickyAndScroll();
        sendResponse({ ok: true });
        return;
      }
      if (msg.type === "START_AREA_SELECTION") {
        const res = await startAreaSelection();
        sendResponse(res);
        return;
      }
      sendResponse({ ok: false, error: "Unhandled message type" });
    })().catch((err) => {
      sendResponse({ ok: false, error: err?.message || String(err) });
    });
    return true;
  });
})();
