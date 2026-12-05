/**
 * Screenshot History Manager & Side-by-Side / Slider Comparison Controller.
 */

import {
  apiFetch,
  confirmAction,
  copyScreenshotToClipboard,
  downloadScreenshotFile,
  formatBytes,
  showToast,
} from "./api.js";

export class HistoryManager {
  constructor({ onOpenPreview, onOpenEditor, onCopy, onDeleted, onUpdateCount }) {
    this.onOpenPreview = onOpenPreview;
    this.onOpenEditor = onOpenEditor;
    this.onCopy = onCopy;
    this.onDeleted = onDeleted;
    this.onUpdateCount = onUpdateCount;

    this.items = [];
    this.currentPage = 1;
    this.compareAId = null;
    this.compareBId = null;

    this.bindEvents();
  }

  bindEvents() {
    let searchTimer = null;
    document.getElementById("historySearchInput").addEventListener("input", () => {
      clearTimeout(searchTimer);
      searchTimer = setTimeout(() => {
        this.currentPage = 1;
        this.load();
      }, 240);
    });

    document.getElementById("historyTypeFilter").addEventListener("change", () => {
      this.currentPage = 1;
      this.load();
    });

    document.getElementById("historySortSelect").addEventListener("change", () => {
      this.currentPage = 1;
      this.load();
    });

    document.getElementById("btnRefreshHistory").addEventListener("click", () => this.load());

    // Comparison controls
    document.querySelectorAll("[data-compare-mode]").forEach((btn) => {
      btn.addEventListener("click", () => {
        document.querySelectorAll("[data-compare-mode]").forEach((b) => b.classList.remove("active"));
        btn.classList.add("active");
        const mode = btn.dataset.compareMode;
        document.getElementById("compareSideBySide").classList.toggle("hidden", mode !== "side");
        document.getElementById("compareSliderView").classList.toggle("hidden", mode !== "slider");
      });
    });

    document.getElementById("compareSelectA").addEventListener("change", (e) => {
      this.compareAId = e.target.value;
      this.renderComparison();
    });

    document.getElementById("compareSelectB").addEventListener("change", (e) => {
      this.compareBId = e.target.value;
      this.renderComparison();
    });

    document.getElementById("compareSliderInput").addEventListener("input", (e) => {
      const pct = Number(e.target.value);
      document.getElementById("compareSliderPct").textContent = `${pct}%`;
      document.getElementById("sliderAfterLayer").style.clipPath = `inset(0 0 0 ${pct}%)`;
      document.getElementById("sliderDivider").style.left = `${pct}%`;
    });
  }

  async load(page = this.currentPage) {
    this.currentPage = page;
    const q = document.getElementById("historySearchInput").value.trim();
    const captureType = document.getElementById("historyTypeFilter").value;
    const ordering = document.getElementById("historySortSelect").value;

    const params = new URLSearchParams({
      page: String(page),
      ordering,
    });
    if (q) params.set("q", q);
    if (captureType && captureType !== "all") params.set("capture_type", captureType);

    try {
      const data = await apiFetch(`/api/screenshots/?${params.toString()}`);
      this.items = data.results || [];
      this.onUpdateCount(data.count ?? this.items.length);
      this.renderGrid(data);
      this.populateCompareSelects();
      return this.items;
    } catch (err) {
      showToast(`Failed to load history: ${err.message}`, "error");
      return [];
    }
  }

  renderGrid(data) {
    const grid = document.getElementById("historyGrid");
    const empty = document.getElementById("historyEmpty");
    const pag = document.getElementById("historyPagination");
    grid.innerHTML = "";
    pag.innerHTML = "";

    if (!this.items.length) {
      empty.classList.remove("hidden");
      return;
    }
    empty.classList.add("hidden");

    for (const item of this.items) {
      const card = document.createElement("article");
      card.className = "history-card";

      const created = new Date(item.created_at).toLocaleString();
      card.innerHTML = `
        <div class="history-thumb" title="Open in Preview">
          <img src="${item.thumbnail_url}" alt="${this.escapeHtml(item.filename)}" loading="lazy" />
          <span class="history-type-tag">${this.escapeHtml(item.capture_type_display || item.capture_type)}</span>
        </div>
        <div class="history-body">
          <div class="history-name" title="${this.escapeHtml(item.filename)}">${this.escapeHtml(item.filename)}</div>
          <div class="history-sub">${item.width}×${item.height} · ${item.image_format} · ${formatBytes(item.file_size)}</div>
          <div class="history-sub">${created}</div>
          <div class="history-actions">
            <button type="button" class="btn btn-sm" data-act="open">Open</button>
            <button type="button" class="btn btn-sm" data-act="copy">Copy</button>
            <button type="button" class="btn btn-sm" data-act="download">Download</button>
            <button type="button" class="btn btn-sm" data-act="edit">Edit</button>
            <button type="button" class="btn btn-sm btn-danger" data-act="delete">Delete</button>
          </div>
        </div>
      `;

      card.querySelector(".history-thumb").addEventListener("click", () => this.onOpenPreview(item));
      card.querySelector('[data-act="open"]').addEventListener("click", () => this.onOpenPreview(item));
      card.querySelector('[data-act="copy"]').addEventListener("click", () => {
        if (this.onCopy) {
          this.onCopy(item);
        } else {
          const isUltraTall = item.height > item.width * 2.5;
          copyScreenshotToClipboard(item, { page: isUltraTall ? 1 : null });
        }
      });
      card.querySelector('[data-act="download"]').addEventListener("click", () => {
        const isUltraTall = item.height > item.width * 3.0;
        const fmt = isUltraTall
          ? item.image_format === "JPG"
            ? "JPG_GRID"
            : "PNG_GRID"
          : item.image_format;
        downloadScreenshotFile(item, { format: fmt });
      });
      card.querySelector('[data-act="edit"]').addEventListener("click", () => this.onOpenEditor(item));
      card.querySelector('[data-act="delete"]').addEventListener("click", async () => {
        const ok = await confirmAction(
          "Delete Screenshot?",
          `Are you sure you want to permanently delete "${item.filename}"?`
        );
        if (!ok) return;
        try {
          await apiFetch(`/api/screenshots/${item.id}/`, { method: "DELETE" });
          showToast("Screenshot deleted.", "success");
          this.onDeleted(item.id);
          await this.load(this.currentPage);
        } catch (err) {
          showToast(err.message, "error");
        }
      });

      grid.appendChild(card);
    }

    if (data.previous) {
      const prevBtn = document.createElement("button");
      prevBtn.type = "button";
      prevBtn.className = "btn btn-sm";
      prevBtn.textContent = "← Previous";
      prevBtn.addEventListener("click", () => this.load(this.currentPage - 1));
      pag.appendChild(prevBtn);
    }
    if (data.next) {
      const nextBtn = document.createElement("button");
      nextBtn.type = "button";
      nextBtn.className = "btn btn-sm";
      nextBtn.textContent = "Next →";
      nextBtn.addEventListener("click", () => this.load(this.currentPage + 1));
      pag.appendChild(nextBtn);
    }
  }

  populateCompareSelects() {
    const selA = document.getElementById("compareSelectA");
    const selB = document.getElementById("compareSelectB");
    if (!selA || !selB) return;

    const optionsHtml = this.items
      .map((item) => `<option value="${item.id}">${this.escapeHtml(item.filename)} (${item.width}×${item.height})</option>`)
      .join("");

    selA.innerHTML = optionsHtml || '<option value="">No screenshots available</option>';
    selB.innerHTML = optionsHtml || '<option value="">No screenshots available</option>';

    if (this.items.length > 0) {
      if (!this.compareAId || !this.items.some((i) => i.id === this.compareAId)) {
        this.compareAId = this.items[0].id;
      }
      if (!this.compareBId || !this.items.some((i) => i.id === this.compareBId)) {
        this.compareBId = (this.items[1] || this.items[0]).id;
      }
      selA.value = this.compareAId;
      selB.value = this.compareBId;
    }
    this.renderComparison();
  }

  setComparePrimary(screenshot) {
    if (!screenshot) return;
    this.compareAId = screenshot.id;
    const selA = document.getElementById("compareSelectA");
    if (selA) selA.value = screenshot.id;
    this.renderComparison();
  }

  renderComparison() {
    const a = this.items.find((i) => i.id === this.compareAId);
    const b = this.items.find((i) => i.id === this.compareBId);

    const imgA = document.getElementById("compareImgA");
    const imgB = document.getElementById("compareImgB");
    const lblA = document.getElementById("compareLabelA");
    const lblB = document.getElementById("compareLabelB");

    if (a) {
      imgA.src = a.image_url;
      imgA.classList.remove("hidden");
      lblA.textContent = `${a.filename} (${a.width}×${a.height})`;
      document.getElementById("sliderBaseImg").src = a.image_url;
    } else {
      imgA.classList.add("hidden");
      lblA.textContent = "Select Screenshot A";
    }

    if (b) {
      imgB.src = b.image_url;
      imgB.classList.remove("hidden");
      lblB.textContent = `${b.filename} (${b.width}×${b.height})`;
      document.getElementById("sliderOverlayImg").src = b.image_url;
    } else {
      imgB.classList.add("hidden");
      lblB.textContent = "Select Screenshot B";
    }
  }

  escapeHtml(str) {
    return String(str || "")
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;")
      .replaceAll("'", "&#39;");
  }
}
