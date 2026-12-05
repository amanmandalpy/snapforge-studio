"""
Browser DOM inspection, lazy-image hydration, sticky-header freezing, and
nested scrollable container handling scripts executed via Playwright.
"""

DETECT_SCROLL_TARGET_JS = """
() => {
    const docEl = document.scrollingElement || document.documentElement;
    const winScrollH = Math.max(
        docEl ? docEl.scrollHeight : 0,
        document.body ? document.body.scrollHeight : 0,
        window.innerHeight
    );
    const winClientH = window.innerHeight || (docEl ? docEl.clientHeight : 900);
    const winDelta = Math.max(0, winScrollH - winClientH);
    const winScrollable = winDelta > 20;

    // Look for a dominant nested scrollable container (common in SaaS dashboards / SPAs / Electron apps)
    let bestNested = null;
    let bestScore = 0;

    const candidates = document.querySelectorAll('main, section, div, article, [data-scrollable], [data-scroll-container]');
    for (const el of candidates) {
        if (el === document.body || el === document.documentElement) continue;
        const style = window.getComputedStyle(el);
        const overflowY = style.overflowY;
        if (overflowY !== 'auto' && overflowY !== 'scroll' && overflowY !== 'overlay') continue;
        const delta = el.scrollHeight - el.clientHeight;
        if (delta <= 80) continue;
        const rect = el.getBoundingClientRect();
        if (rect.width < window.innerWidth * 0.35 || rect.height < window.innerHeight * 0.35) continue;
        // Prefer the dominant internal scroller when window is locked or internal scroller holds clearly more content
        if (!winScrollable || delta > winDelta * 1.15) {
            const score = rect.width * rect.height + delta * 10;
            if (score > bestScore) {
                bestScore = score;
                bestNested = el;
            }
        }
    }

    if (bestNested) {
        bestNested.setAttribute('data-snapforge-scroll-target', '1');
        const rect = bestNested.getBoundingClientRect();
        return {
            mode: 'element',
            scrollHeight: bestNested.scrollHeight,
            clientHeight: bestNested.clientHeight,
            scrollWidth: bestNested.scrollWidth,
            clientWidth: bestNested.clientWidth,
            scrollY: Math.round(bestNested.scrollTop),
            origScrollY: Math.round(bestNested.scrollTop),
            dpr: window.devicePixelRatio || 1,
            rect: { x: rect.x, y: rect.y, width: rect.width, height: rect.height }
        };
    }

    const curWinY = Math.round(window.scrollY || (docEl ? docEl.scrollTop : 0));
    return {
        mode: 'window',
        scrollHeight: winScrollH,
        clientHeight: winClientH,
        scrollWidth: docEl ? docEl.scrollWidth : window.innerWidth,
        clientWidth: window.innerWidth,
        scrollY: curWinY,
        origScrollY: curWinY,
        dpr: window.devicePixelRatio || 1,
        rect: null
    };
}
"""

FIND_CLEAN_CUT_BOUNDARY_JS = """
({ mode, maxVisibleHeight, minVisibleHeight }) => {
    const isElementMode = mode === 'element';
    const root = isElementMode
        ? document.querySelector('[data-snapforge-scroll-target="1"]')
        : document.body;
    if (!root) {
        return { cutRelY: maxVisibleHeight, clippedPrevented: false };
    }

    const rootRect = isElementMode ? root.getBoundingClientRect() : { top: 0, bottom: window.innerHeight, left: 0, right: window.innerWidth };
    const originTop = isElementMode ? rootRect.top : 0;
    const minCut = Math.max(80, minVisibleHeight || Math.floor(maxVisibleHeight * 0.40));

    // Identify leaf card / row blocks inside the scroll viewport
    const selector = '[data-app-card], [data-card], .app-card, .card, [role="listitem"], [role="row"], article, li, tr, section, .band, main > div > div';
    const rawNodes = Array.from(root.querySelectorAll(selector));

    const cards = [];
    for (const el of rawNodes) {
        if (el === root || el.hasAttribute('data-snapforge-sticky-handled')) continue;
        const st = window.getComputedStyle(el);
        if (st.display === 'none' || st.visibility === 'hidden') continue;
        if (st.position === 'fixed' || st.position === 'sticky') continue;

        const r = el.getBoundingClientRect();
        if (r.height < 24 || r.width < 120) continue;
        // Skip mega wrapper containers that hold multiple rows inside
        if (r.height > maxVisibleHeight * 0.92) continue;

        const relTop = r.top - originTop;
        const relBot = r.bottom - originTop;
        if (relBot <= 0 || relTop >= maxVisibleHeight + 160) continue;
        cards.push({ top: relTop, bottom: relBot });
    }

    if (!cards.length) {
        return { cutRelY: maxVisibleHeight, clippedPrevented: false };
    }

    // Deduplicate overlapping ancestor/nested bounds and sort top-to-bottom
    cards.sort((a, b) => (a.top - b.top) || (b.bottom - a.bottom));

    // Detect any card straddling the bottom boundary (maxVisibleHeight)
    let crossingTop = null;
    for (const c of cards) {
        if (c.top < maxVisibleHeight - 1 && c.bottom > maxVisibleHeight + 1) {
            // Only cut before this card if doing so leaves at least minCut visible content
            if (c.top >= minCut) {
                if (crossingTop === null || c.top < crossingTop) {
                    crossingTop = c.top;
                }
            }
        }
    }

    if (crossingTop === null) {
        return { cutRelY: maxVisibleHeight, clippedPrevented: false };
    }

    // Find the last completely visible card bottom cleanly above crossingTop
    let lastCompleteBottom = 0;
    for (const c of cards) {
        if (c.bottom <= crossingTop + 1 && c.bottom > lastCompleteBottom) {
            lastCompleteBottom = c.bottom;
        }
    }

    let safeCut;
    if (lastCompleteBottom >= minCut - 40 && lastCompleteBottom <= crossingTop) {
        // Cut right in the middle of the gap between the last uncut card and the next card
        safeCut = Math.floor((lastCompleteBottom + crossingTop) / 2);
    } else {
        safeCut = Math.floor(Math.max(minCut, crossingTop - 2));
    }

    safeCut = Math.max(minCut, Math.min(maxVisibleHeight, safeCut));
    return { cutRelY: safeCut, clippedPrevented: safeCut < maxVisibleHeight };
}
"""

PREPARE_PAGE_JS = """
async () => {
    try {
        if (document.fonts && document.fonts.ready) {
            await Promise.race([
                document.fonts.ready,
                new Promise(r => setTimeout(r, 4000))
            ]);
        }
    } catch (_) {}

    // Disable smooth scrolling during automated capture so coordinates are exact
    if (!document.getElementById('snapforge-capture-style')) {
        const style = document.createElement('style');
        style.id = 'snapforge-capture-style';
        style.textContent = 'html, body, * { scroll-behavior: auto !important; }';
        document.head && document.head.appendChild(style);
    }

    // Encourage lazy images to load eagerly
    document.querySelectorAll('img[loading="lazy"]').forEach(img => {
        img.setAttribute('loading', 'eager');
    });
}
"""

TRIGGER_LAZY_ASSETS_IN_VIEW_JS = """
async (timeoutMs) => {
    const imgs = Array.from(document.querySelectorAll('img'));
    const pending = [];

    for (const img of imgs) {
        // Hydrate common data-src patterns if src is empty/placeholder
        const dataSrc = img.getAttribute('data-src') || img.getAttribute('data-lazy-src') || img.getAttribute('data-original');
        if (dataSrc && (!img.getAttribute('src') || img.getAttribute('src').startsWith('data:image/gif'))) {
            img.setAttribute('src', dataSrc);
        }
        if (img.getAttribute('loading') === 'lazy') {
            img.setAttribute('loading', 'eager');
        }
        if (!img.complete) {
            pending.push(new Promise(resolve => {
                img.addEventListener('load', resolve, { once: true });
                img.addEventListener('error', resolve, { once: true });
            }));
        }
    }

    if (pending.length > 0) {
        await Promise.race([
            Promise.all(pending),
            new Promise(r => setTimeout(r, timeoutMs || 2000))
        ]);
    }
    await new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)));
}
"""

SCROLL_TO_JS = """
({ mode, y }) => {
    if (mode === 'element') {
        const target = document.querySelector('[data-snapforge-scroll-target="1"]');
        if (target) {
            target.scrollTop = y;
            target.dispatchEvent(new Event('scroll', { bubbles: true }));
            return {
                scrollY: Math.round(target.scrollTop),
                scrollHeight: target.scrollHeight,
                clientHeight: target.clientHeight
            };
        }
    }
    window.scrollTo({ top: y, left: 0, behavior: 'instant' });
    window.dispatchEvent(new Event('scroll'));
    const docEl = document.scrollingElement || document.documentElement;
    return {
        scrollY: Math.round(window.scrollY || (docEl ? docEl.scrollTop : 0)),
        scrollHeight: Math.max(
            docEl ? docEl.scrollHeight : 0,
            document.body ? document.body.scrollHeight : 0,
            window.innerHeight
        ),
        clientHeight: window.innerHeight || (docEl ? docEl.clientHeight : 900)
    };
}
"""

FREEZE_STICKY_HEADERS_JS = """
() => {
    const elements = document.querySelectorAll('*');
    let count = 0;
    for (const el of elements) {
        if (el.dataset.snapforgeStickyHandled) continue;
        const style = window.getComputedStyle(el);
        if (style.position === 'fixed') {
            el.dataset.snapforgeStickyHandled = 'fixed';
            el.dataset.snapforgeOrigVisibility = el.style.visibility || '';
            el.style.setProperty('visibility', 'hidden', 'important');
            count++;
        } else if (style.position === 'sticky') {
            el.dataset.snapforgeStickyHandled = 'sticky';
            el.dataset.snapforgeOrigPosition = el.style.position || '';
            el.style.setProperty('position', 'relative', 'important');
            count++;
        }
    }
    return count;
}
"""

RESTORE_STICKY_HEADERS_JS = """
() => {
    document.querySelectorAll('[data-snapforge-sticky-handled]').forEach(el => {
        const kind = el.dataset.snapforgeStickyHandled;
        if (kind === 'fixed') {
            if (el.dataset.snapforgeOrigVisibility) {
                el.style.visibility = el.dataset.snapforgeOrigVisibility;
            } else {
                el.style.removeProperty('visibility');
            }
        } else if (kind === 'sticky') {
            if (el.dataset.snapforgeOrigPosition) {
                el.style.position = el.dataset.snapforgeOrigPosition;
            } else {
                el.style.removeProperty('position');
            }
        }
        delete el.dataset.snapforgeStickyHandled;
        delete el.dataset.snapforgeOrigVisibility;
        delete el.dataset.snapforgeOrigPosition;
    });
    const styleEl = document.getElementById('snapforge-capture-style');
    if (styleEl) styleEl.remove();
}
"""

RESTORE_SCROLL_TARGET_JS = """
({ mode, y }) => {
    if (mode === 'element') {
        const target = document.querySelector('[data-snapforge-scroll-target="1"]');
        if (target) {
            target.scrollTop = y || 0;
            target.removeAttribute('data-snapforge-scroll-target');
        }
    } else {
        window.scrollTo({ top: y || 0, left: 0, behavior: 'instant' });
    }
}
"""
