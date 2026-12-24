(() => {
  const handlers = {};
  const state = {
    activeTab: "council",
    pendingFetches: 0
  };

  function escapeHtml(s) {
    return String(s ?? "").replace(/[&<>"']/g, c => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
    }[c]));
  }

  function fmtTok(n) {
    const v = Number(n || 0);
    if (v >= 1e9) return (v / 1e9).toFixed(2) + "B";
    if (v >= 1e6) return (v / 1e6).toFixed(1) + "M";
    if (v >= 1e3) return (v / 1e3).toFixed(1) + "K";
    return String(v);
  }

  function fmtUsd(v) {
    const n = Number(v || 0);
    if (n === 0) return "$0.00";
    if (n < 0.01) return "$" + n.toFixed(4);
    return "$" + n.toFixed(2);
  }

  function fmtDuration(sec) {
    if (sec === null || sec === undefined) return "—";
    const s = Math.max(0, Math.floor(Number(sec)));
    if (s < 60) return s + "s";
    const m = Math.floor(s / 60);
    if (m < 60) return m + "m " + (s % 60) + "s";
    const h = Math.floor(m / 60);
    if (h < 24) return h + "h " + (m % 60) + "m";
    const d = Math.floor(h / 24);
    return d + "d " + (h % 24) + "h";
  }

  function loadingPill(text) {
    return `<span class="loading-pill"><span class="spinner"></span>${escapeHtml(text)}</span>`;
  }

  function beginFetch() {
    state.pendingFetches += 1;
    document.body.classList.add("is-fetching");
  }

  function endFetch() {
    state.pendingFetches = Math.max(0, state.pendingFetches - 1);
    if (state.pendingFetches === 0) {
      document.body.classList.remove("is-fetching");
    }
  }

  function setStatus(htmlOrText) {
    const el = document.getElementById("statusTxt");
    if (el) el.innerHTML = htmlOrText;
  }

  function toast(msg, kind = "") {
    const stack = document.getElementById("toastStack");
    if (!stack) return;
    const el = document.createElement("div");
    el.className = "toast" + (kind ? " is-" + kind : "");
    el.textContent = msg;
    stack.appendChild(el);
    setTimeout(() => {
      el.style.opacity = "0";
      el.style.transition = "opacity 200ms";
      setTimeout(() => el.remove(), 220);
    }, 3600);
  }

  function openModal(id) {
    const el = document.getElementById(id);
    if (el) el.hidden = false;
  }

  function closeModal(id) {
    const el = document.getElementById(id);
    if (el) el.hidden = true;
  }

  function infoTip(text) {
    return `<span class="info-tip" tabindex="0" data-tip="${escapeHtml(text)}" aria-label="${escapeHtml(text)}">?</span>`;
  }

  function applyTheme(theme) {
    const t = theme === "dark" ? "dark" : "light";
    document.documentElement.dataset.theme = t;
    const btn = document.getElementById("roundtableThemeBtn");
    if (btn) btn.textContent = t === "dark" ? "Light" : "Dark";
    try { localStorage.setItem("rt_ui_theme", t); } catch (_) {}
  }

  function bindTooltips() {
    const tip = document.createElement("div");
    tip.className = "hub-tooltip";
    tip.setAttribute("role", "tooltip");
    tip.hidden = true;
    document.body.appendChild(tip);

    let anchor = null;
    function show(el) {
      const text = el.getAttribute("data-tip");
      if (!text) return;
      tip.textContent = text;
      tip.hidden = false;
      const r = el.getBoundingClientRect();
      const pad = 8;
      const top = r.top >= tip.offsetHeight + 16 ? r.top - tip.offsetHeight - 8 : r.bottom + 8;
      const left = Math.max(pad, Math.min(window.innerWidth - tip.offsetWidth - pad, r.left + r.width / 2 - tip.offsetWidth / 2));
      tip.style.top = Math.round(top) + "px";
      tip.style.left = Math.round(left) + "px";
    }
    function hide() { anchor = null; tip.hidden = true; }

    document.addEventListener("pointerover", e => {
      const el = e.target.closest?.(".info-tip");
      if (el) { anchor = el; show(el); }
    });
    document.addEventListener("pointerout", e => {
      if (anchor && e.target.closest?.(".info-tip") === anchor && e.relatedTarget?.closest?.(".info-tip") !== anchor) hide();
    });
    document.addEventListener("focusin", e => {
      const el = e.target.closest?.(".info-tip");
      if (el) { anchor = el; show(el); }
    });
    document.addEventListener("focusout", e => {
      if (anchor && e.target.closest?.(".info-tip") === anchor) hide();
    });
    window.addEventListener("scroll", hide, true);
  }

  const ICONS = {
    antigravity: `<svg class="ico" viewBox="0 0 16 16" fill="none" aria-hidden="true"><path d="M8 1.5L14 13.5H10.8L8 7.7L5.2 13.5H2L8 1.5Z" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round"/><circle cx="8" cy="11.2" r="1.2" fill="currentColor"/></svg>`,
    codex: `<svg class="ico" viewBox="0 0 16 16" fill="none" aria-hidden="true"><rect x="1.8" y="2.2" width="12.4" height="11.6" rx="2.2" stroke="currentColor" stroke-width="1.4"/><path d="M4.8 6L7.3 8L4.8 10" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/><path d="M8.6 10.2H11.4" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/></svg>`,
    claude: `<svg class="ico" viewBox="0 0 16 16" fill="none" aria-hidden="true"><circle cx="8" cy="8" r="5.8" stroke="currentColor" stroke-width="1.4"/><path d="M8 4.2V11.8M4.2 8H11.8M5.3 5.3L10.7 10.7M10.7 5.3L5.3 10.7" stroke="currentColor" stroke-width="1.3" stroke-linecap="round"/></svg>`
  };

  function registerTab(name, handler) {
    handlers[name] = handler;
  }

  function bindGlobalUi() {
    let savedTheme = "light";
    try { savedTheme = localStorage.getItem("rt_ui_theme") || "light"; } catch (_) {}
    applyTheme(savedTheme);

    document.getElementById("roundtableThemeBtn")?.addEventListener("click", () => {
      applyTheme(document.documentElement.dataset.theme === "dark" ? "light" : "dark");
    });
    document.getElementById("roundtableHelpBtn")?.addEventListener("click", () => {
      openModal("roundtableHelpModal");
    });

    document.querySelectorAll("[data-close-modal]").forEach(btn => {
      btn.addEventListener("click", () => closeModal(btn.dataset.closeModal));
    });
    document.querySelectorAll(".modal-backdrop").forEach(bg => {
      bg.addEventListener("click", e => {
        if (e.target === bg) bg.hidden = true;
      });
    });
    document.addEventListener("keydown", e => {
      if (e.key === "Escape") {
        document.querySelectorAll(".modal-backdrop:not([hidden])").forEach(bg => {
          bg.hidden = true;
        });
      }
    });
    bindTooltips();
  }

  window.Hub = {
    state,
    icons: ICONS,
    infoTip,
    escapeHtml,
    fmtTok,
    fmtUsd,
    fmtDuration,
    loadingPill,
    beginFetch,
    endFetch,
    setStatus,
    toast,
    openModal,
    closeModal,
    registerTab,
    isTab: t => t === "council"
  };

  document.addEventListener("DOMContentLoaded", () => {
    bindGlobalUi();
    if (handlers.council && handlers.council.onActivate) {
      handlers.council.onActivate(true);
    }
  });
})();
