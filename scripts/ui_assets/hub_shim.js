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

  const ICONS = {
    antigravity: `<svg class="ico" viewBox="0 0 16 16" fill="none" aria-hidden="true"><path d="M8 1.5L14 13.5H10.8L8 7.7L5.2 13.5H2L8 1.5Z" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round"/><circle cx="8" cy="11.2" r="1.2" fill="currentColor"/></svg>`,
    codex: `<svg class="ico" viewBox="0 0 16 16" fill="none" aria-hidden="true"><rect x="1.8" y="2.2" width="12.4" height="11.6" rx="2.2" stroke="currentColor" stroke-width="1.4"/><path d="M4.8 6L7.3 8L4.8 10" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/><path d="M8.6 10.2H11.4" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/></svg>`,
    claude: `<svg class="ico" viewBox="0 0 16 16" fill="none" aria-hidden="true"><circle cx="8" cy="8" r="5.8" stroke="currentColor" stroke-width="1.4"/><path d="M8 4.2V11.8M4.2 8H11.8M5.3 5.3L10.7 10.7M10.7 5.3L5.3 10.7" stroke="currentColor" stroke-width="1.3" stroke-linecap="round"/></svg>`
  };

  function registerTab(name, handler) {
    handlers[name] = handler;
  }

  function bindGlobalUi() {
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
  }

  window.Hub = {
    state,
    icons: ICONS,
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
