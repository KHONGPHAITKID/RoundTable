(() => {
  const {
    escapeHtml, fmtTok, fmtUsd, fmtDuration, icons, infoTip, loadingPill,
    beginFetch, endFetch, setStatus, toast, openModal
  } = window.Hub;

  const state = {
    sessions: [],
    kpis: {},
    typeFilter: "all",     // "all" | "roundtable" | "council"
    liveOnly: false,
    search: "",
    railCollapsed: false,
    followLatest: true,
    viewMode: "summary",   // "summary" | "matrix" | "transcript"
    problemExpanded: false,
    showRawDoc: false,
    selectedSessionId: null,
    detail: null,
    selectedParticipantId: null,
    selectedRound: 1,
    inspectorTab: "answer", // "answer" | "brief" | "changes" | "tools" | "activity" | "positions"
    toolFilter: "all",      // "all" | "run" | "no" | "cmd" | "read" | "write" | "web"
    toolSearch: "",
    toolNewestFirst: true,
    activityAgentFilter: "all",
    activityKindFilter: "all",
    activityErrorsOnly: false,
    noteDraft: "",
    lastListSig: "",
    lastDetailSig: "",
    lastUpdatedAt: 0,
    fetchError: null,
    scrollCache: new Map(),
    timer: null,
    inFlight: false
  };

  function providerIcon(provider) {
    const p = String(provider || "").toLowerCase();
    if (p === "codex") return icons.codex;
    if (p === "claude") return icons.claude;
    return icons.antigravity;
  }

  function providerDisplayName(provider) {
    const p = String(provider || "").toLowerCase();
    if (p === "codex") return "Codex";
    if (p === "claude") return "Claude";
    if (p === "gemini") return "Gemini";
    return provider || "Agent";
  }

  function statusTagClass(status) {
    const s = String(status || "").toUpperCase();
    if (s === "RUNNING") return "is-doing";
    if (s === "CONVERGED" || s === "APPROVED" || s === "DONE") return "is-ok";
    if (s === "NEED_USER" || s === "REVISE" || s === "DIVIDED" || s === "PAUSED_USER_NOTES" || s === "CAP_REACHED" || s === "STALLED" || s === "TOKEN_CAPPED" || s === "CANCELLED") return "is-warn";
    if (s === "ERROR" || s === "BLOCKED" || s === "DROPPED") return "is-signal";
    return "is-src";
  }

  function heroClass(status, degraded) {
    const s = String(status || "").toUpperCase();
    if (s === "RUNNING") return "is-doing";
    if ((s === "CONVERGED" || s === "APPROVED") && !degraded) return "is-ok";
    if (s === "ERROR" || s === "BLOCKED") return "is-signal";
    return "is-warn";
  }

  function friendlyStatus(status) {
    const s = String(status || "PENDING").toUpperCase();
    const map = {
      CONVERGED: "Agreed",
      OPEN: "Discussing",
      NEED_USER: "Needs You",
      DROPPED: "Timed Out",
      RUNNING: "Working",
      CAP_REACHED: "Max Rounds",
      STALLED: "Stalled",
      SLEEPING: "Sleeping",
      TOKEN_CAPPED: "Token Cap",
      CANCELLED: "Cancelled",
      PAUSED_USER_NOTES: "Paused (Note)",
      ERROR: "Error",
      DONE: "Done",
      APPROVED: "Approved",
      REVISE: "Needs Changes",
      BLOCKED: "Blocked",
      DIVIDED: "Split View",
      PENDING: "Waiting"
    };
    return map[s] || s.replace(/_/g, " ");
  }

  function statusLabel(status) {
    return String(status || "PENDING").replace(/_/g, " ").toUpperCase();
  }

  function fmtAgo(tsSec) {
    if (!tsSec) return "—";
    const diff = Math.max(0, Math.floor(Date.now() / 1000 - Number(tsSec)));
    if (diff < 60) return `${diff}s ago`;
    if (diff < 3600) return `${Math.floor(diff / 60)}m ago`;
    if (diff < 86400) return `${Math.floor(diff / 3600)}h ago`;
    return `${Math.floor(diff / 86400)}d ago`;
  }

  function fmtCost(val) {
    if (val === null || val === undefined || !Number.isFinite(Number(val))) return "—";
    return fmtUsd(Number(val));
  }

  function fmtCostOrEst(costUsd, estUsd) {
    if (costUsd !== null && costUsd !== undefined && Number.isFinite(Number(costUsd))) {
      const estPart = (estUsd !== null && estUsd !== undefined && Number.isFinite(Number(estUsd)) && Math.abs(Number(estUsd) - Number(costUsd)) > 0.01)
        ? ` (~${fmtUsd(Number(estUsd))} est.)`
        : "";
      return `${fmtUsd(Number(costUsd))}${estPart}`;
    }
    if (estUsd !== null && estUsd !== undefined && Number.isFinite(Number(estUsd))) {
      return `~${fmtUsd(Number(estUsd))} est.`;
    }
    return "—";
  }

  function fmtTokensMaybe(tokObj, hasTokens) {
    if (hasTokens === false && (!tokObj || !tokObj.total)) return "—";
    return fmtTok(tokObj?.total || 0);
  }

  function stripTrailerLines(text) {
    if (!text) return "";
    const lines = String(text).split(/\r?\n/);
    while (lines.length && !lines[lines.length - 1].trim()) lines.pop();
    while (lines.length) {
      const cleaned = lines[lines.length - 1].trim().replace(/^[-*•]\s+/, "").replace(/^[*`\s]+|[*`\s]+$/g, "");
      if (/^(STATUS|PROPOSAL|VERDICT):/i.test(cleaned)) {
        lines.pop();
        while (lines.length && !lines[lines.length - 1].trim()) lines.pop();
      } else {
        break;
      }
    }
    return lines.join("\n");
  }

  function firstSnippet(text, maxLen = 170) {
    const clean = stripTrailerLines(text).replace(/[#*`>_]+/g, " ").replace(/\s+/g, " ").trim();
    if (!clean) return "";
    return clean.length > maxLen ? clean.slice(0, maxLen) + "…" : clean;
  }

  function renderMarkdown(md) {
    if (!md || !String(md).trim()) {
      return { html: '<div class="empty-state">No content recorded yet.</div>', headings: [] };
    }
    const lines = String(md).split(/\r?\n/);
    let html = "";
    const headings = [];
    let inList = false;
    let inOl = false;
    let inTable = false;
    let inCode = false;
    let codeBuf = [];

    const closeLists = () => {
      if (inList) { html += "</ul>"; inList = false; }
      if (inOl) { html += "</ol>"; inOl = false; }
    };
    const closeTable = () => {
      if (inTable) { html += "</tbody></table>"; inTable = false; }
    };
    const closeCode = () => {
      if (inCode) {
        html += `<pre><code>${escapeHtml(codeBuf.join("\n"))}</code></pre>`;
        codeBuf = [];
        inCode = false;
      }
    };
    const inlineFmt = t => {
      let out = escapeHtml(t);
      out = out.replace(/`([^`]+)`/g, "<code>$1</code>");
      out = out.replace(/\*\*([^*]+)\*\*/g, "<b>$1</b>");
      out = out.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g,
        '<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>');
      return out;
    };
    const pushHeading = (level, text) => {
      const id = `ch-${headings.length}-${text.toLowerCase().replace(/[^a-z0-9]+/g, "-").slice(0, 32)}`;
      headings.push({ id, level, text });
      html += `<h${level} id="${escapeHtml(id)}">${inlineFmt(text)}</h${level}>`;
    };

    for (const rawLine of lines) {
      if (rawLine.trim().startsWith("```")) {
        if (inCode) closeCode();
        else { closeLists(); closeTable(); inCode = true; }
        continue;
      }
      if (inCode) { codeBuf.push(rawLine); continue; }
      const t = rawLine.trim();
      if (!t) { closeLists(); closeTable(); continue; }
      if (t.startsWith("|") && t.endsWith("|")) {
        closeLists();
        const cells = t.slice(1, -1).split("|").map(c => c.trim());
        if (cells.every(c => /^:?-{2,}:?$/.test(c))) continue;
        if (!inTable) {
          inTable = true;
          html += "<table><thead><tr>" + cells.map(c => `<th>${inlineFmt(c)}</th>`).join("") + "</tr></thead><tbody>";
        } else {
          html += "<tr>" + cells.map(c => `<td>${inlineFmt(c)}</td>`).join("") + "</tr>";
        }
        continue;
      }
      closeTable();
      if (t.startsWith("#### ")) { closeLists(); pushHeading(4, t.slice(5)); }
      else if (t.startsWith("### ")) { closeLists(); pushHeading(3, t.slice(4)); }
      else if (t.startsWith("## ")) { closeLists(); pushHeading(2, t.slice(3)); }
      else if (t.startsWith("# ")) { closeLists(); pushHeading(1, t.slice(2)); }
      else if (t.startsWith("> ")) {
        closeLists();
        html += `<blockquote style="margin:6px 0;padding:4px 10px;border-left:3px solid var(--rule);color:var(--muted);">${inlineFmt(t.slice(2))}</blockquote>`;
      } else if (/^[-*]\s+/.test(t)) {
        if (inOl) { html += "</ol>"; inOl = false; }
        if (!inList) { html += "<ul>"; inList = true; }
        html += `<li>${inlineFmt(t.replace(/^[-*]\s+/, ""))}</li>`;
      } else if (/^\d+\.\s+/.test(t)) {
        if (inList) { html += "</ul>"; inList = false; }
        if (!inOl) { html += "<ol>"; inOl = true; }
        html += `<li>${inlineFmt(t.replace(/^\d+\.\s+/, ""))}</li>`;
      } else if (t === "---") {
        closeLists();
        html += '<hr style="border:0;border-top:1px solid var(--rule);margin:12px 0;">';
      } else {
        closeLists();
        html += `<p>${inlineFmt(t)}</p>`;
      }
    }
    closeCode();
    closeLists();
    closeTable();
    return { html: `<div class="md-body">${html}</div>`, headings };
  }

  function filteredSessions() {
    const q = state.search.trim().toLowerCase();
    return state.sessions.filter(s => {
      if (state.liveOnly && !s.live) return false;
      if (state.typeFilter === "roundtable" && s.kind !== "roundtable") return false;
      if (state.typeFilter === "council" && s.kind !== "council") return false;
      if (!q) return true;
      const hay = [
        s.title, s.subtitle, s.name, s.room_id, s.outcome,
        ...(s.participants || []).map(p => `${p.seat_code || ""} ${p.label} ${p.provider} ${p.model || ""}`)
      ].join(" ").toLowerCase();
      return hay.includes(q);
    });
  }

  function roundNumbersForDetail(d) {
    const nums = new Set();
    for (const p of (d?.participants || [])) {
      for (const r of (p.rounds || [])) {
        if (r.round) nums.add(Number(r.round));
      }
    }
    const out = Array.from(nums).sort((a, b) => a - b);
    return out.length ? out : [1];
  }

  function scrollKey() {
    return `${state.selectedSessionId || ""}|${state.viewMode}|${state.selectedParticipantId || ""}|${state.selectedRound}|${state.inspectorTab}`;
  }

  function saveScrollPositions() {
    const k = scrollKey();
    const docEl = document.getElementById("councilDocBody");
    const stepEl = document.getElementById("councilStepList");
    if (docEl || stepEl) {
      state.scrollCache.set(k, {
        doc: docEl ? docEl.scrollTop : 0,
        steps: stepEl ? stepEl.scrollTop : 0
      });
    }
  }

  function restoreScrollPositions() {
    const saved = state.scrollCache.get(scrollKey());
    if (!saved) return;
    const docEl = document.getElementById("councilDocBody");
    const stepEl = document.getElementById("councilStepList");
    if (docEl) docEl.scrollTop = saved.doc || 0;
    if (stepEl) stepEl.scrollTop = saved.steps || 0;
  }

  function pickDefaultRound(d) {
    const nums = roundNumbersForDetail(d);
    if (d.live) {
      let newestRunning = 0;
      for (const p of (d.participants || [])) {
        for (const r of (p.rounds || [])) {
          if (r.running && Number(r.round) > newestRunning) newestRunning = Number(r.round);
        }
      }
      if (newestRunning > 0) return newestRunning;
    }
    return nums[nums.length - 1];
  }

  function setSessionHash(id) {
    if (!id) return;
    const next = `#session=${encodeURIComponent(id)}`;
    if (window.location.hash !== next) {
      try { history.replaceState(null, "", next); } catch (_) {}
    }
  }

  function readSessionFromHash() {
    const h = window.location.hash || "";
    const m = h.match(/^#session=(.+)$/);
    return m ? decodeURIComponent(m[1]) : null;
  }

  function buildFallbackTranscript(d) {
    const lines = [`# ${d.title || d.name}`, "", `- **Outcome:** ${friendlyStatus(d.outcome)} (\`${d.outcome}\`)`];
    if (d.problem) lines.push("", "## Question", "", d.problem);
    const rounds = roundNumbersForDetail(d);
    for (const rn of rounds) {
      lines.push("", "---", "", `## Round ${rn}`);
      for (const p of (d.participants || [])) {
        const r = (p.rounds || []).find(x => Number(x.round) === rn);
        if (!r) continue;
        lines.push("", `### ${p.label} (${providerDisplayName(p.provider)} · ${r.model || p.model || "default"}) — ${friendlyStatus(r.status)}`);
        if (r.proposal) lines.push(`**Recommendation:** ${r.proposal}`, "");
        lines.push((r.answer || r.error || "(no output)").trim());
      }
    }
    return lines.join("\n") + "\n";
  }

  function downloadTextFile(filename, content) {
    const blob = new Blob([content], { type: "text/markdown;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  function outcomeNarrative(d) {
    const participants = d.participants || [];
    const active = participants.filter(p => !p.dropped);
    const dropped = participants.filter(p => p.dropped);
    const outcome = String(d.outcome || "running").toUpperCase();

    if (d.live) {
      return {
        headline: `Debate in progress — Round ${d.rounds_completed || 1} of ${d.max_rounds || "?"}`,
        desc: `${(d.working || []).length} agent(s) are actively thinking and checking files right now. Responses appear automatically as each round finishes.`
      };
    }
    if (outcome === "CONVERGED") {
      if (d.degraded && dropped.length) {
        const names = dropped.map(x => x.label).join(", ");
        return {
          headline: `Agreed (Partial Panel) — ${active.length} of ${participants.length} agents reached consensus`,
          desc: `${names} timed out or failed and was dropped automatically so the remaining agents could finish.`
        };
      }
      return {
        headline: `Agreed — All ${active.length} agents converged on a shared solution`,
        desc: `Completed after ${d.rounds_completed || 1} round(s). Review the agreed recommendation below.`
      };
    }
    if (outcome === "NEED_USER") {
      return {
        headline: "Needs Your Decision",
        desc: "The agents hit a product, scope, or priority tradeoff that only you can decide. Pick an option or send a note below."
      };
    }
    if (outcome === "CAP_REACHED") {
      return {
        headline: `Stopped Before Full Consensus (${d.rounds_completed}/${d.max_rounds})`,
        desc: d.outcome_reason || "The agents hit a round or budget limit with differing viewpoints. Compare each agent's final recommendation below."
      };
    }
    if (outcome === "CANCELLED") {
      return {
        headline: "Stopped by User",
        desc: d.outcome_reason || "Debate was cancelled before completion. No failure strikes were recorded."
      };
    }
    if (outcome === "STALLED") {
      return {
        headline: "Stopped Early — Agents Stopped Moving (Stalled)",
        desc: "Two peer rounds passed without changes in positions. Compare each agent's recommendation below or leave a note to steer them."
      };
    }
    if (outcome === "PAUSED_USER_NOTES") {
      return {
        headline: "Paused — Note Received",
        desc: "A note was sent to the room inbox. Review it below before starting another round."
      };
    }
    if (outcome === "APPROVED") {
      return { headline: "Approved", desc: "All reviewers approved the work." };
    }
    if (outcome === "DIVIDED") {
      return { headline: "Split Opinions", desc: "Reviewers returned different verdicts. Compare their positions below." };
    }
    if (outcome === "ERROR") {
      return { headline: "Stopped With Errors", desc: "One or more agents failed before finishing. Check the cards below for error details." };
    }
    return {
      headline: `${friendlyStatus(outcome)}`,
      desc: `Finished after ${d.rounds_completed || 1} round(s).`
    };
  }

  function renderWelcomeEmpty() {
    return `
      <div class="rt-welcome-card">
        <div>
          <h2 style="margin:0 0 6px;font-size:19px;">Welcome to Roundtable Trace</h2>
          <p style="margin:0;color:var(--muted);font-size:13.5px;">
            No debates or council sessions found yet in your local store. Start your first multi-agent debate in Codex, Antigravity, or Claude Code:
          </p>
        </div>
        <div>
          <div class="sec-meta" style="margin-bottom:4px;"><b>Codex CLI:</b></div>
          <div class="rt-cmd-box">
            <span>$roundtable Review this design and agree on the safest migration plan</span>
            <button class="btn-secondary btn-sm" data-copy-txt="$roundtable Review this design and agree on the safest migration plan">Copy</button>
          </div>
        </div>
        <div>
          <div class="sec-meta" style="margin-bottom:4px;"><b>Antigravity / Claude Code:</b></div>
          <div class="rt-cmd-box">
            <span>/roundtable Compare caching options for our session store</span>
            <button class="btn-secondary btn-sm" data-copy-txt="/roundtable Compare caching options for our session store">Copy</button>
          </div>
        </div>
        <div class="sec-meta">
          This viewer updates automatically every 3 seconds as soon as a debate begins.
        </div>
      </div>
    `;
  }

  function renderSessionList() {
    const list = filteredSessions();
    const metaEl = document.getElementById("councilListMeta");
    const liveCount = state.kpis?.live_sessions || 0;
    if (metaEl) metaEl.textContent = `${list.length} of ${state.sessions.length} · ${liveCount} live`;
    const box = document.getElementById("councilSessionList");
    if (!box) return;
    if (!list.length) {
      box.innerHTML = '<div class="empty-state" style="padding:18px 8px;">No matching debates yet.</div>';
      return;
    }
    box.innerHTML = list.map(s => {
      const sel = s.id === state.selectedSessionId;
      const kindTag = s.kind === "roundtable"
        ? '<span class="tag is-accent">Debate</span>'
        : '<span class="tag is-src">Review</span>';
      const statusHtml = s.live
        ? '<span class="tag is-doing"><span class="live-dot"></span>Live</span>'
        : `<span class="tag ${statusTagClass(s.outcome)}">${escapeHtml(friendlyStatus(s.outcome))}</span>`;
      const costStr = s.has_cost
        ? ` · ${fmtUsd(s.cost_usd)}`
        : (s.has_estimated_cost ? ` · ~${fmtUsd(s.estimated_usd)}` : "");
      const subHtml = s.subtitle
        ? `<div class="council-sess-sub">${escapeHtml(s.subtitle)}</div>`
        : "";
      return `
        <button class="council-sess-item ${sel ? "is-selected" : ""}" data-sess-id="${escapeHtml(s.id)}">
          <div class="council-sess-top">
            <span style="display:inline-flex;align-items:center;gap:4px;">${kindTag}${statusHtml}</span>
            <span class="mono" style="font-size:10px;color:var(--muted);">${escapeHtml(fmtAgo(s.changed_ts))}</span>
          </div>
          <div class="council-sess-title" title="${escapeHtml(s.title || s.name)}">${escapeHtml(s.title || s.name)}</div>
          ${subHtml}
          <div class="council-sess-meta">
            <span>${s.participants_count || 0} agents · Round ${s.rounds_completed || 0}</span>
            <span>${fmtTok(s.tokens?.total || 0)}${costStr}</span>
          </div>
        </button>
      `;
    }).join("");

    box.querySelectorAll("[data-sess-id]").forEach(btn => {
      btn.addEventListener("click", () => {
        const id = btn.dataset.sessId;
        if (id !== state.selectedSessionId) {
          saveScrollPositions();
          state.selectedSessionId = id;
          state.selectedParticipantId = null;
          state.problemExpanded = false;
          state.showRawDoc = false;
          state.followLatest = true;
          state.inspectorTab = "answer";
          state.toolFilter = "all";
          state.toolSearch = "";
          state.activityAgentFilter = "all";
          state.activityKindFilter = "all";
          state.lastDetailSig = "";
          setSessionHash(id);
          renderSessionList();
          fetchDetail(id, true, true);
        }
      });
    });
  }

  function stepSummary(step) {
    if (!step) return "No actions recorded yet";
    const st = step.state ? `[${String(step.state).toUpperCase()}] ` : "";
    return `${st}${String(step.kind || "tool").toUpperCase()} · ${step.text || step.tool || ""}`;
  }

  function renderSummaryView(d, participants, roundNums) {
    const nar = outcomeNarrative(d);
    const hCls = heroClass(d.outcome, d.degraded);

    // Group active final proposals to avoid repeating identical agreed text 5 times
    const proposalGroups = new Map();
    for (const p of participants) {
      if (p.dropped) continue;
      const lastR = (p.rounds || [])[p.rounds.length - 1];
      const prop = (p.proposal || lastR?.proposal || "").trim();
      if (!prop) continue;
      if (!proposalGroups.has(prop)) proposalGroups.set(prop, []);
      proposalGroups.get(prop).push(p);
    }

    let proposalsHtml = "";
    if (proposalGroups.size > 0) {
      const cards = Array.from(proposalGroups.entries()).map(([text, sup]) => {
        const badges = sup.map(p => `<span class="tag">${providerIcon(p.provider)} ${escapeHtml(p.label)}</span>`).join(" ");
        return `
          <div class="rt-proposal-card">
            <div class="rt-proposal-meta">
              <span><b>${sup.length === participants.filter(x => !x.dropped).length ? "Shared Solution" : "Recommendation"}</b> (${sup.length} agent${sup.length > 1 ? "s" : ""})</span>
              <span style="display:flex;gap:4px;flex-wrap:wrap;">${badges}</span>
            </div>
            <div class="rt-proposal-text">${escapeHtml(text)}</div>
          </div>
        `;
      }).join("");
      proposalsHtml = `<div class="rt-proposal-list">${cards}</div>`;
    } else if (!d.live) {
      proposalsHtml = '<div class="sec-meta">No final one-line recommendation was recorded yet — open an agent below to read their full response.</div>';
    }

    const problemCard = d.problem
      ? `
        <div class="rt-problem-card">
          <div class="rt-problem-head">
            <span>What they were asked</span>
            <button class="btn-secondary btn-sm" id="rtToggleProblemBtn">${state.problemExpanded ? "Show less" : "Show full question"}</button>
          </div>
          <div class="rt-problem-body ${state.problemExpanded ? "" : "is-clamped"}">${escapeHtml(d.problem)}</div>
        </div>
      `
      : "";

    const agentCards = participants.map(p => {
      const rounds = p.rounds || [];
      const lastR = rounds[rounds.length - 1];
      const statusTxt = friendlyStatus(p.status);
      const takeaway = p.dropped || String(p.status).toUpperCase() === "ERROR"
        ? (p.error || "Did not finish this round.")
        : (p.proposal || lastR?.proposal || firstSnippet(lastR?.answer || "") || (p.running ? "Analyzing files and drafting response…" : "Waiting for turn…"));
      const modelTxt = p.model || "default model";
      const timeTxt = p.seconds ? fmtDuration(p.seconds) : "—";
      const canRead = Boolean(lastR && (lastR.answer || lastR.error));
      return `
        <div class="rt-agent-card ${p.dropped ? "is-dropped" : ""}">
          <div>
            <div class="rt-agent-head">
              <div>
                <div class="rt-agent-role">${escapeHtml(p.label)}</div>
                <div class="rt-agent-sub">
                  ${providerIcon(p.provider)}
                  <span>${escapeHtml(providerDisplayName(p.provider))} · <code>${escapeHtml(modelTxt)}</code></span>
                </div>
              </div>
              <span class="tag ${statusTagClass(p.status)}">${p.running ? '<span class="live-dot"></span>' : ""}${escapeHtml(statusTxt)}</span>
            </div>
            <div class="rt-agent-take" style="margin-top:10px;">${escapeHtml(takeaway)}</div>
          </div>
          <div class="rt-agent-foot">
            <span>${rounds.length} round(s) · ${timeTxt}${p.cost_usd ? ` · ${fmtCost(p.cost_usd)}` : (p.estimated_usd ? ` · ~${fmtUsd(p.estimated_usd)} est.` : "")}</span>
            <span style="display:flex;gap:6px;">
              ${canRead ? `<button class="btn-secondary btn-sm" data-read-agent="${escapeHtml(p.id)}">Read Answer</button>` : ""}
              <button class="btn-secondary btn-sm" data-inspect-agent="${escapeHtml(p.id)}">Rounds →</button>
            </span>
          </div>
        </div>
      `;
    }).join("");

    const divWarn = d.synthesis?.proposal_divergence_warning
      ? `<div class="stale-callout is-warn">${escapeHtml(d.synthesis.proposal_divergence_warning)}</div>`
      : "";

    const openObjs = d.open_objections || [];
    const evLedger = d.evidence_ledger || [];
    const evRej = d.evidence_rejections || [];
    const evTail = d.events || [];
    const metaBadges = [
      openObjs.length ? `<span class="tag is-warn">${openObjs.length} Open Objection(s)</span>` : "",
      evLedger.length ? `<span class="tag is-src">${evLedger.length} Evidence Item(s)</span>` : "",
      evRej.length ? `<span class="tag is-signal">${evRej.length} Rejected Citation(s)</span>` : "",
      evTail.length ? `<span class="tag is-src">${evTail.length} Event(s)</span>` : "",
    ].filter(Boolean).join(" ");

    const continueBanner = (!d.live && ["NEED_USER", "PAUSED_USER_NOTES", "STALLED", "CAP_REACHED"].includes(String(d.outcome || "").toUpperCase()))
      ? `<div class="rt-problem-card" style="margin-top:10px;">
           <div class="rt-problem-head"><span class="rt-problem-title">Resume This Session</span></div>
           <div class="rt-problem-body mono" style="font-size:12px;user-select:all;">python3 ~/.agents/skills/roundtable/scripts/roundtable.py --session "${escapeHtml(d.session_dir || d.name)}" --continue --note "..."</div>
         </div>`
      : "";

    const reportCard = d.report
      ? `<div class="rt-problem-card" style="margin-top:10px;">
           <div class="rt-problem-head"><span class="rt-problem-title">Executive Report (report.md)</span><span style="display:flex;gap:4px;flex-wrap:wrap;">${metaBadges}</span></div>
           <div class="council-md" style="max-height:240px;overflow:auto;">${renderMarkdown(d.report).html}</div>
         </div>`
      : (metaBadges ? `<div style="margin-top:10px;display:flex;gap:6px;flex-wrap:wrap;">${metaBadges}</div>` : "");

    return `
      <div class="rt-hero ${hCls}">
        <div class="rt-hero-top">
          <div class="rt-hero-headline">
            <span class="tag ${statusTagClass(d.live ? "RUNNING" : d.outcome)}">${d.live ? '<span class="live-dot"></span>' : ""}${escapeHtml(nar.headline)}</span>
            ${d.degraded ? '<span class="tag is-warn">Partial Panel</span>' : ""}
          </div>
          <div style="display:flex;gap:6px;flex-wrap:wrap;">
            <button class="btn-secondary btn-sm" id="rtCopySummaryBtn">Copy Summary</button>
            <button class="btn-secondary btn-sm" id="rtDownloadTranscriptBtn">Download .md</button>
          </div>
        </div>
        <div class="rt-hero-desc">${escapeHtml(nar.desc)}</div>
        ${divWarn}
        ${proposalsHtml}
        ${problemCard}
        ${continueBanner}
        ${reportCard}
      </div>

      <div class="section" style="margin-bottom:0;">
        <div class="sec-head" style="margin-bottom:12px;">
          <h2>Agents &amp; Final Takes (${participants.length})</h2>
          <span class="sec-meta">Click <b>Read Answer</b> for the full explanation or <b>Rounds →</b> to inspect step-by-step details</span>
        </div>
        <div class="rt-agent-grid">${agentCards}</div>
      </div>
    `;
  }

  function renderInspectorBody(d, activeP, activeR, roundNums) {
    if (state.inspectorTab === "positions") {
      const rn = state.selectedRound;
      const groups = new Map();
      let responded = 0;
      for (const p of (d.participants || [])) {
        const r = (p.rounds || []).find(x => Number(x.round) === rn);
        const key = r ? String(r.status || "DONE").toUpperCase() : "MISSING";
        if (r && key !== "PENDING") responded += 1;
        if (!groups.has(key)) groups.set(key, []);
        groups.get(key).push({ p, r });
      }
      const order = ["APPROVED", "CONVERGED", "REVISE", "OPEN", "BLOCKED", "NEED_USER", "RUNNING", "DONE", "ERROR", "DROPPED", "MISSING"];
      const keys = Array.from(groups.keys()).sort((a, b) => {
        const ia = order.indexOf(a);
        const ib = order.indexOf(b);
        return (ia === -1 ? 99 : ia) - (ib === -1 ? 99 : ib);
      });
      const blocks = keys.map(k => {
        const items = groups.get(k);
        const rows = items.map(({ p, r }) => {
          const text = r?.proposal || r?.error || (r?.answer ? firstSnippet(r.answer, 180) : "No response");
          return `
            <div class="council-pos-row">
              <span class="council-seat-code">${escapeHtml(p.seat_code || "")}</span>
              <span class="acct" style="overflow:hidden;text-overflow:ellipsis;">${providerIcon(p.provider)}${escapeHtml(p.label)}</span>
              <span style="color:var(--ink);overflow-wrap:anywhere;">${escapeHtml(text)}</span>
              ${r ? `<button class="btn-secondary btn-sm" data-jump-seat="${escapeHtml(p.id)}" data-jump-round="${rn}">Open</button>` : '<span class="sec-meta">—</span>'}
            </div>
          `;
        }).join("");
        return `
          <div class="council-pos-group">
            <div class="council-pos-head">
              <span class="tag ${statusTagClass(k)}">${escapeHtml(friendlyStatus(k))}</span>
              <span class="mono sec-meta">${items.length} agent(s)</span>
            </div>
            ${rows}
          </div>
        `;
      }).join("");
      return `
        <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:10px;flex-wrap:wrap;gap:8px;">
          <b>Round ${rn} · All Agent Positions</b>
          <span class="sec-meta mono">${responded}/${(d.participants || []).length} responded</span>
        </div>
        ${blocks}
      `;
    }

    if (state.inspectorTab === "changes") {
      const rounds = activeP?.rounds || [];
      let prevStatus = null;
      const rows = rounds.map(r => {
        const shift = prevStatus && prevStatus !== r.status ? `${friendlyStatus(prevStatus)} → ${friendlyStatus(r.status)}` : "—";
        prevStatus = r.status;
        return `
          <tr class="row-click" data-jump-seat="${escapeHtml(activeP.id)}" data-jump-round="${r.round}">
            <td class="mono"><b>Round ${r.round}</b></td>
            <td><span class="tag ${statusTagClass(r.status)}">${escapeHtml(friendlyStatus(r.status))}</span></td>
            <td class="mono" style="font-size:11px;color:var(--muted);">${escapeHtml(shift)}</td>
            <td class="num mono">${r.seconds ? fmtDuration(r.seconds) : "—"}</td>
            <td class="num mono">${fmtTokensMaybe(r.tokens, r.has_tokens)}</td>
            <td class="num mono">${fmtCostOrEst(r.cost_usd, r.estimated_usd)}</td>
            <td class="num mono">${r.steps_total ?? r.steps_count ?? 0}${r.error_steps ? ` <span style="color:var(--signal);">(${r.error_steps} err)</span>` : ""}</td>
            <td style="max-width:340px;">${escapeHtml(r.proposal || r.verdict || r.error || "—")}</td>
          </tr>
        `;
      }).join("") || '<tr><td colspan="8" class="empty-state">No rounds recorded.</td></tr>';
      return `
        <div class="table-scroll">
          <table>
            <thead>
              <tr>
                <th>Round</th>
                <th>Status</th>
                <th>Change</th>
                <th class="num">Time</th>
                <th class="num">Tokens</th>
                <th class="num">USD</th>
                <th class="num">Actions</th>
                <th>Recommendation</th>
              </tr>
            </thead>
            <tbody>${rows}</tbody>
          </table>
        </div>
      `;
    }

    if (state.inspectorTab === "tools") {
      const rawSteps = activeR?.steps || [];
      const q = state.toolSearch.trim().toLowerCase();
      let shown = rawSteps.filter(st => {
        if (state.toolFilter === "run" && st.state !== "run") return false;
        if (state.toolFilter === "no" && st.state !== "no") return false;
        if (["cmd", "read", "write", "web"].includes(state.toolFilter) && st.kind !== state.toolFilter) return false;
        if (!q) return true;
        return `${st.kind || ""} ${st.tool || ""} ${st.text || ""}`.toLowerCase().includes(q);
      });
      if (state.toolNewestFirst) shown = [...shown].reverse();
      const filters = [
        ["all", "All"], ["run", "Running"], ["no", "Errors"],
        ["cmd", "Commands"], ["read", "File Reads"], ["write", "Edits"], ["web", "Web"]
      ];
      const chipHtml = filters.map(([k, lbl]) =>
        `<button class="council-chip ${state.toolFilter === k ? "is-active" : ""}" data-tool-filter="${k}">${lbl}</button>`
      ).join("");
      const rows = shown.map((st, idx) => {
        const seq = st.seq ?? (idx + 1);
        const exitBadge = st.exit_code !== undefined && st.exit_code !== null && st.exit_code !== 0
          ? ` <span class="tag is-signal">exit ${st.exit_code}</span>` : "";
        return `
          <div class="council-step-row">
            <span class="council-step-seq">#${seq}</span>
            <span class="council-step-kind is-${escapeHtml(st.kind || "tool")}">${escapeHtml(st.kind || "tool")}</span>
            <span class="council-step-text">${escapeHtml(st.text || st.tool || "")}${exitBadge}</span>
            <span class="council-step-state ${escapeHtml(st.state || "ok")}">${escapeHtml(st.state || "")}</span>
          </div>
        `;
      }).join("") || `<div class="empty-state" style="padding:24px 10px;">${activeR?.running && !rawSteps.length ? "Waiting for tool activity…" : "No matching tool steps."}</div>`;
      const retainedNote = activeR?.steps_truncated
        ? `<div class="council-round-bar is-divided" style="margin:8px 10px;">Showing last ${activeR.steps_retained} of ${activeR.steps_total} recorded actions.</div>`
        : "";
      return `
        <div class="council-pane">
          <div class="council-pane-head">
            <div class="council-chip-row">${chipHtml}</div>
            <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">
              <input class="field-input" id="councilToolSearch" placeholder="Filter actions…" value="${escapeHtml(state.toolSearch)}" style="width:160px;padding:3px 7px;font-size:11.5px;">
              <button class="btn-secondary btn-sm" id="councilToolOrderBtn">${state.toolNewestFirst ? "Newest first" : "Oldest first"}</button>
            </div>
          </div>
          ${retainedNote}
          <div class="council-step-list" id="councilStepList">${rows}</div>
        </div>
      `;
    }

    if (state.inspectorTab === "activity") {
      const allEv = d.activity_stream || [];
      const shown = allEv.filter(ev => {
        if (state.activityAgentFilter !== "all" && ev.participant_id !== state.activityAgentFilter) return false;
        if (state.activityKindFilter !== "all" && ev.kind !== state.activityKindFilter) return false;
        if (state.activityErrorsOnly && ev.state !== "no") return false;
        return true;
      });
      const agentOpts = [
        `<option value="all" ${state.activityAgentFilter === "all" ? "selected" : ""}>All agents (${allEv.length})</option>`,
        ...(d.participants || []).map(p => `<option value="${escapeHtml(p.id)}" ${state.activityAgentFilter === p.id ? "selected" : ""}>${escapeHtml(p.seat_code)} · ${escapeHtml(p.label)}</option>`)
      ].join("");
      const kindOpts = ["all", "cmd", "read", "write", "web", "agent", "say", "tool"]
        .map(k => `<option value="${k}" ${state.activityKindFilter === k ? "selected" : ""}>${k === "all" ? "All types" : k.toUpperCase()}</option>`).join("");
      const rows = shown.map(ev => `
        <div class="council-step-row is-stream">
          <span class="council-step-seq">R${ev.round}·#${ev.seq}</span>
          <span class="council-seat-code" title="${escapeHtml(ev.label)}">${escapeHtml(ev.seat_code || ev.provider)}</span>
          <span class="council-step-kind is-${escapeHtml(ev.kind || "tool")}">${escapeHtml(ev.kind || "tool")}</span>
          <span class="council-step-text">${escapeHtml(ev.text || ev.tool || "")}</span>
          <span class="council-step-state ${escapeHtml(ev.state || "ok")}">${escapeHtml(ev.state || "")}</span>
        </div>
      `).join("") || '<div class="empty-state" style="padding:24px 10px;">No matching events.</div>';
      const truncBanner = d.activity_truncated
        ? `<div class="council-round-bar is-divided" style="margin:8px 10px;">Showing last ${allEv.length} of ${d.activity_total} recorded events.</div>`
        : "";
      return `
        <div class="council-pane">
          <div class="council-pane-head">
            <span>All Actions by Round</span>
            <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">
              <select class="field-select" id="councilActAgentSel" style="width:auto;min-width:140px;padding:3px 6px;font-size:11.5px;">${agentOpts}</select>
              <select class="field-select" id="councilActKindSel" style="width:auto;min-width:96px;padding:3px 6px;font-size:11.5px;">${kindOpts}</select>
              <button class="council-chip ${state.activityErrorsOnly ? "is-active" : ""}" id="councilActErrBtn">Errors only</button>
            </div>
          </div>
          ${truncBanner}
          <div class="council-step-list" id="councilStepList">${rows}</div>
        </div>
      `;
    }

    // Answer or Brief tab
    const isBrief = state.inspectorTab === "brief";
    const rawDoc = isBrief ? (activeR?.brief || "") : (activeR?.answer || "");
    const docText = (!isBrief && !state.showRawDoc) ? stripTrailerLines(rawDoc) : rawDoc;
    const docTrunc = isBrief ? activeR?.brief_truncated : activeR?.answer_truncated;
    const rendered = renderMarkdown(docText);
    const jumpHtml = rendered.headings.length >= 3
      ? `<select class="field-select" id="councilHeadingJump" style="width:auto;max-width:220px;padding:2px 6px;font-size:11.5px;">
          <option value="">Jump to section…</option>
          ${rendered.headings.map(h => `<option value="${escapeHtml(h.id)}">${"— ".repeat(Math.max(0, h.level - 1))}${escapeHtml(h.text.slice(0, 40))}</option>`).join("")}
        </select>`
      : "";
    const pinnedProp = !isBrief && activeR?.proposal
      ? `<div class="rt-pinned-prop"><span><b>Recommendation:</b> ${escapeHtml(activeR.proposal)}</span><span class="tag ${statusTagClass(activeR.status)}">${escapeHtml(friendlyStatus(activeR.status))}</span></div>`
      : "";
    const errHtml = activeR?.error ? `<div class="stale-callout" style="margin:8px 12px 0;">${escapeHtml(activeR.error)}</div>` : "";
    const warnHtml = activeR?.warning ? `<div class="stale-callout is-warn" style="margin:8px 12px 0;">${escapeHtml(activeR.warning)}</div>` : "";
    const truncHtml = docTrunc
      ? '<div class="sec-meta" style="padding:6px 14px;border-top:1px solid var(--rule);background:var(--subtle);">Long file truncated for display.</div>'
      : "";

    return `
      <div class="council-pane">
        <div class="council-pane-head">
          <span>${isBrief ? "Prompt Given" : "Response"} · ${escapeHtml(activeP?.label || "")} · Round ${state.selectedRound}</span>
          <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">
            ${jumpHtml}
            ${!isBrief ? `<button class="council-chip ${state.showRawDoc ? "is-active" : ""}" id="councilRawToggleBtn">Raw</button>` : ""}
            <button class="btn-secondary btn-sm" id="councilExpandDocBtn">Expand</button>
            <button class="btn-secondary btn-sm" id="councilCopyDocBtn">Copy</button>
          </div>
        </div>
        ${pinnedProp}${errHtml}${warnHtml}
        <div class="council-doc-body" id="councilDocBody"><div class="council-reader-measure">${state.showRawDoc ? `<pre>${escapeHtml(rawDoc)}</pre>` : rendered.html}</div></div>
        ${truncHtml}
      </div>
    `;
  }

  function renderMatrixView(d, participants, activeP, activeR, roundNums) {
    const activeSum = (d.round_summaries || []).find(rs => Number(rs.round) === state.selectedRound);
    const roundSumText = activeSum
      ? `Round ${activeSum.round}: ${activeSum.responded}/${activeSum.total} responded · ${activeSum.summary || "—"}`
      : `Round ${state.selectedRound}`;

    const matrixHeaders = roundNums.map(rn => {
      const rs = (d.round_summaries || []).find(x => Number(x.round) === rn);
      const isActiveCol = state.inspectorTab === "positions" && state.selectedRound === rn;
      return `
        <th style="text-align:center;">
          <button class="council-rhead-btn ${isActiveCol ? "is-active" : ""}" data-round-head="${rn}" title="Compare all agent positions in Round ${rn}">
            <span>R${rn}</span>
            <span style="font-size:9.5px;font-weight:500;">${rs ? `${rs.responded}/${rs.total}` : ""}</span>
          </button>
        </th>
      `;
    }).join("");

    const matrixRows = participants.map((p, rowIdx) => {
      const rounds = p.rounds || [];
      let prevStatus = null;
      const cells = roundNums.map((rn, colIdx) => {
        const r = rounds.find(x => Number(x.round) === rn);
        if (!r) return `<td><div class="council-cell-btn is-empty">—</div></td>`;
        const shifted = prevStatus && prevStatus !== r.status && !r.running;
        prevStatus = r.status;
        const selected = p.id === state.selectedParticipantId && rn === state.selectedRound && state.inspectorTab !== "positions";
        const cls = ["council-cell-btn", selected ? "is-selected" : "", r.running ? "is-running" : ""].filter(Boolean).join(" ");
        const metaTxt = `${r.seconds ? fmtDuration(r.seconds) : "—"} · ${r.steps_total ?? r.steps_count ?? 0} act`;
        return `
          <td>
            <button class="${cls}" data-m-row="${rowIdx}" data-m-col="${colIdx}" data-cell-agent="${escapeHtml(p.id)}" data-cell-round="${rn}" title="${escapeHtml(r.proposal || friendlyStatus(r.status))}">
              <span class="tag ${statusTagClass(r.status)}">${r.running ? '<span class="live-dot"></span>' : ""}${escapeHtml(friendlyStatus(r.status))}</span>
              <span class="council-cell-meta">${metaTxt}</span>
              ${shifted ? `<span class="council-cell-shift">was ${escapeHtml(friendlyStatus(rounds[rounds.indexOf(r) - 1]?.status))}</span>` : ""}
            </button>
          </td>
        `;
      }).join("");
      const modelTxt = p.model || "default";
      const actTxt = p.running && !p.latest_step ? "Working…" : stepSummary(p.latest_step);
      return `
        <tr>
          <td class="is-sticky">
            <button class="council-seat-btn" data-seat-pick="${escapeHtml(p.id)}" title="${escapeHtml(p.mandate || p.id)}">
              <div class="council-seat-row1">
                <span class="council-seat-code">${escapeHtml(p.seat_code || "")}</span>
                <span style="display:inline-flex;width:13px;height:13px;flex-shrink:0;">${providerIcon(p.provider)}</span>
                <span class="council-seat-title">${escapeHtml(p.label)}</span>
              </div>
              <div class="council-seat-sub">${escapeHtml(providerDisplayName(p.provider))} · ${escapeHtml(modelTxt)}</div>
              <div class="council-seat-act">${escapeHtml(actTxt)}</div>
            </button>
          </td>
          ${cells}
          <td class="num mono" style="white-space:nowrap;">${totalSecFmt(p.seconds)}</td>
          <td class="num mono" style="white-space:nowrap;">${fmtTokensMaybe(p.tokens, p.has_tokens)}</td>
          <td class="num mono" style="white-space:nowrap;">${fmtCostOrEst(p.cost_usd, p.estimated_usd)}</td>
        </tr>
      `;
    }).join("") || '<tr><td colspan="5" class="empty-state">No agents found.</td></tr>';

    const tabBtn = (id, label) =>
      `<button role="tab" aria-selected="${state.inspectorTab === id}" data-itab="${id}">${label}</button>`;
    const rStepsCount = activeR ? (activeR.steps_total ?? activeR.steps_count ?? 0) : 0;
    const prevBtnDisabled = roundNums.indexOf(state.selectedRound) <= 0 ? "disabled" : "";
    const nextBtnDisabled = roundNums.indexOf(state.selectedRound) >= roundNums.length - 1 ? "disabled" : "";

    const seatPills = participants.map(p => `
      <button class="rt-seat-pill ${p.id === activeP?.id ? "is-active" : ""} ${p.dropped ? "is-dropped" : ""}" data-pill-agent="${escapeHtml(p.id)}">
        ${providerIcon(p.provider)}
        <span>${escapeHtml(p.label)}</span>
      </button>
    `).join("");

    return `
      <div class="section" style="margin-bottom:0;">
        <div class="council-matrix-wrap">
          <table class="council-matrix" id="councilMatrix">
            <thead>
              <tr>
                <th class="is-sticky">Agent / Model / Latest Action</th>
                ${matrixHeaders}
                <th class="num">Time</th>
                <th class="num">Tokens</th>
                <th class="num">USD</th>
              </tr>
            </thead>
            <tbody>${matrixRows}</tbody>
          </table>
        </div>

        <div class="council-round-bar ${activeSum?.divided ? "is-divided" : ""}">
          <span class="mono"><b>${escapeHtml(roundSumText)}</b>${activeSum?.divided ? " · disagreement remains" : ""}</span>
          <button class="btn-secondary btn-sm" id="councilViewPositionsBtn">Compare Round ${state.selectedRound} positions →</button>
        </div>
      </div>

      <div class="section" style="margin-bottom:0;">
        <div class="rt-seat-pills">${seatPills}</div>
        <div class="council-inspector-head">
          <div style="min-width:0;">
            <div class="council-inspector-title">${escapeHtml(activeP?.label || "—")} · Round ${state.selectedRound}</div>
            <div class="council-inspector-meta">
              ${escapeHtml(providerDisplayName(activeP?.provider))} · ${escapeHtml(activeR?.model || activeP?.model || "default model")} ·
              ${activeR?.seconds ? fmtDuration(activeR.seconds) : "—"} ·
              ${fmtTokensMaybe(activeR?.tokens, activeR?.has_tokens)} tokens ·
              ${fmtCost(activeR?.cost_usd)} USD
            </div>
          </div>
          <div style="display:flex;align-items:center;gap:6px;">
            <button class="btn-secondary btn-sm" id="councilPrevRoundBtn" ${prevBtnDisabled}>← Prev Round</button>
            <button class="btn-secondary btn-sm" id="councilNextRoundBtn" ${nextBtnDisabled}>Next Round →</button>
          </div>
        </div>

        <div class="council-subbar">
          <div class="tabs" role="tablist">
            ${tabBtn("answer", "Answer")}
            ${tabBtn("brief", "Prompt Given")}
            ${tabBtn("changes", "Round History")}
            ${tabBtn("tools", `Actions (${rStepsCount})`)}
            ${tabBtn("activity", `All Activity (${(d.activity_stream || []).length})`)}
            ${tabBtn("positions", `Round ${state.selectedRound} Positions`)}
          </div>
        </div>

        ${renderInspectorBody(d, activeP, activeR, roundNums)}
      </div>
    `;
  }

  function renderTranscriptView(d) {
    const mdText = d.transcript && d.transcript.trim() ? d.transcript : buildFallbackTranscript(d);
    const rendered = renderMarkdown(mdText);
    return `
      <div class="council-pane">
        <div class="council-pane-head">
          <span>Complete Debate Transcript</span>
          <div style="display:flex;gap:6px;">
            <button class="btn-secondary btn-sm" id="rtCopyTranscriptBtn">Copy Markdown</button>
            <button class="btn-secondary btn-sm" id="rtDownloadTranscriptBtn">Download .md</button>
          </div>
        </div>
        <div class="council-doc-body" style="max-height:70vh;"><div class="council-reader-measure">${rendered.html}</div></div>
      </div>
    `;
  }

  function renderDetail() {
    const container = document.getElementById("councilDetail");
    if (!container) return;
    if (!state.sessions.length && !state.detail) {
      container.innerHTML = renderWelcomeEmpty();
      container.querySelectorAll("[data-copy-txt]").forEach(btn => {
        btn.addEventListener("click", async () => {
          try {
            await navigator.clipboard.writeText(btn.dataset.copyTxt || "");
            toast("Prompt copied!", "ok");
          } catch (_) {
            toast("Copy failed", "err");
          }
        });
      });
      return;
    }

    const d = state.detail;
    if (!d) {
      container.innerHTML = '<div class="section empty-state">Select a debate on the left to see its summary and agent answers.</div>';
      return;
    }

    saveScrollPositions();
    const prevNoteInput = document.getElementById("councilNoteInput");
    const noteWasFocused = prevNoteInput && document.activeElement === prevNoteInput;
    const noteCursor = noteWasFocused ? prevNoteInput.selectionStart : null;
    if (prevNoteInput) state.noteDraft = prevNoteInput.value;
    const prevToolSearch = document.getElementById("councilToolSearch");
    const toolSearchFocused = prevToolSearch && document.activeElement === prevToolSearch;
    const toolCursor = toolSearchFocused ? prevToolSearch.selectionStart : null;

    const participants = d.participants || [];
    if (!state.selectedParticipantId || !participants.some(p => p.id === state.selectedParticipantId)) {
      state.selectedParticipantId = participants[0]?.id || null;
    }
    const roundNums = roundNumbersForDetail(d);
    if (!roundNums.includes(state.selectedRound)) {
      state.selectedRound = pickDefaultRound(d);
    }

    const activeP = participants.find(p => p.id === state.selectedParticipantId) || participants[0];
    const activeR = activeP ? (activeP.rounds || []).find(r => Number(r.round) === state.selectedRound) : null;

    const kindBadge = d.kind === "roundtable"
      ? '<span class="tag is-accent">Roundtable Debate</span>'
      : '<span class="tag is-src">Council Review</span>';
    const outcomeBadge = d.live
      ? '<span class="tag is-doing"><span class="live-dot"></span>Live</span>'
      : `<span class="tag ${statusTagClass(d.outcome)}">${escapeHtml(friendlyStatus(d.outcome))}</span>`;

    const totalAgentSec = participants.reduce((acc, p) => acc + Number(p.seconds || 0), 0);
    const costLabel = d.has_cost
      ? fmtUsd(d.cost_usd)
      : (d.has_estimated_cost ? `~${fmtUsd(d.estimated_usd)}` : "—");
    const costSub = d.has_cost
      ? `${d.cost_reported_seats || 0}/${participants.length} metered` + (d.has_estimated_cost ? ` · ~${fmtUsd(d.estimated_usd)} all-model est.` : "")
      : (d.has_estimated_cost ? "Model-rate est. (~/.council/pricing.json)" : "CLI subscription");
    const updatedTxt = state.lastUpdatedAt ? `Updated ${fmtAgo(state.lastUpdatedAt / 1000)}` : "";

    const staleBanner = state.fetchError
      ? `<div class="council-stale-banner"><span><b>Connection hiccup:</b> ${escapeHtml(state.fetchError)}</span><button class="btn-secondary btn-sm" id="councilRetryBtn">Retry</button></div>`
      : "";

    const stopBtn = d.live
      ? `<button class="btn-danger btn-sm" id="councilStopBtn">Stop Agents (${(d.working || []).length})</button>`
      : "";

    const modeBodyHtml = state.viewMode === "summary"
      ? renderSummaryView(d, participants, roundNums)
      : state.viewMode === "transcript"
        ? renderTranscriptView(d)
        : renderMatrixView(d, participants, activeP, activeR, roundNums);

    const notes = d.user_notes || [];
    const hostMsgs = d.host_messages || [];
    const notesOpen = d.live || notes.some(n => !n.seen) ? "open" : "";
    const notesHtml = notes.length
      ? `<div class="council-notes-list">${notes.map(n => `<div class="council-note-item"><b>Your note${n.seen ? "" : " (queued)"}:</b> ${escapeHtml(n.text)}</div>`).join("")}</div>`
      : "";
    const hostHtml = hostMsgs.length
      ? `<div class="council-notes-list">${hostMsgs.map(m => `<div class="council-note-item" style="border-left-color:var(--ink);background:var(--subtle);"><b>Host:</b> ${escapeHtml(String(m.text || "").slice(0, 500))}</div>`).join("")}</div>`
      : "";

    container.innerHTML = `
      ${staleBanner}
      <div class="section" style="margin-bottom:0;">
        <div class="council-head">
          <div style="min-width:0;">
            <h2 class="council-head-title">${escapeHtml(d.title || d.name)}</h2>
            <div class="council-head-sub">
              ${kindBadge} ${outcomeBadge}
              <span>${participants.length} agents · ${d.rounds_completed || 1} rounds</span>
              ${d.degraded ? '<span class="tag is-warn">Partial Panel</span>' : ""}
              ${updatedTxt ? `<span>${escapeHtml(updatedTxt)}</span>` : ""}
            </div>
          </div>
          <div class="council-head-actions">
            <label class="switch-wrap" title="Keep view on the newest active round while agents are running">
              <input type="checkbox" id="councilFollowToggle" ${state.followLatest ? "checked" : ""}>
              <span class="switch-track"></span>
              <span>Follow latest</span>
            </label>
            ${stopBtn}
          </div>
        </div>

        <div class="council-stat-strip" style="margin-bottom:0;">
          <div class="council-stat">
            <div class="council-stat-lbl">Agents ${infoTip("How many AI roles participated in this session.")}</div>
            <div class="council-stat-val">${participants.length}${d.live ? ` · ${(d.working || []).length} working` : ""}</div>
            <div class="council-stat-sub">${d.kind === "roundtable" ? "Multi-round debate" : "Code/plan review"}</div>
          </div>
          <div class="council-stat">
            <div class="council-stat-lbl">Total Work Time</div>
            <div class="council-stat-val">${totalAgentSec ? fmtDuration(totalAgentSec) : "—"}</div>
            <div class="council-stat-sub">Combined across agents</div>
          </div>
          <div class="council-stat">
            <div class="council-stat-lbl">Tokens ${infoTip("Approximate amount of text read and written across all turns.")}</div>
            <div class="council-stat-val">${fmtTok(d.tokens?.total || 0)}</div>
            <div class="council-stat-sub">Context + output</div>
          </div>
          <div class="council-stat">
            <div class="council-stat-lbl">API Cost ${infoTip("Direct USD cost reported by metered API seats such as Claude.")}</div>
            <div class="council-stat-val">${costLabel}</div>
            <div class="council-stat-sub">${escapeHtml(costSub)}</div>
          </div>
        </div>
      </div>

      <div class="rt-mode-bar">
        <div class="rt-mode-tabs" role="tablist" aria-label="View mode">
          <button class="rt-mode-btn" role="tab" aria-selected="${state.viewMode === "summary"}" data-vmode="summary">Summary</button>
          <button class="rt-mode-btn" role="tab" aria-selected="${state.viewMode === "matrix"}" data-vmode="matrix">Round-by-Round Matrix</button>
          <button class="rt-mode-btn" role="tab" aria-selected="${state.viewMode === "transcript"}" data-vmode="transcript">Full Transcript</button>
        </div>
        <span class="sec-meta">${state.viewMode === "summary" ? "Plain-English overview" : state.viewMode === "matrix" ? "Detailed per-round trace & tool calls" : "Complete Markdown log"}</span>
      </div>

      ${modeBodyHtml}

      <details class="section council-details" ${notesOpen}>
        <summary>
          <span>Steer / Leave a Note ${notes.length ? `<span class="tag is-accent">${notes.length}</span>` : ""}</span>
          <span class="sec-meta">Sends a message to pause or guide the next round</span>
        </summary>
        ${hostHtml}
        ${notesHtml}
        <form class="council-note-bar" id="councilNoteForm">
          <input class="field-input" id="councilNoteInput" placeholder="Example: Focus only on PostgreSQL, skip Redis…" value="${escapeHtml(state.noteDraft)}">
          <button type="submit" class="btn-primary btn-sm">Send Note</button>
        </form>
      </details>
    `;

    // Bind mode tabs
    container.querySelectorAll("[data-vmode]").forEach(btn => {
      btn.addEventListener("click", () => {
        saveScrollPositions();
        state.viewMode = btn.dataset.vmode;
        renderDetail();
      });
    });

    // Summary bindings
    document.getElementById("rtToggleProblemBtn")?.addEventListener("click", () => {
      state.problemExpanded = !state.problemExpanded;
      renderDetail();
    });
    document.getElementById("rtCopySummaryBtn")?.addEventListener("click", async () => {
      const lines = [
        `# ${d.title || d.name}`,
        `Outcome: ${outcomeNarrative(d).headline}`,
        "",
        ...participants.map(p => {
          const lastR = (p.rounds || [])[p.rounds.length - 1];
          const prop = p.proposal || lastR?.proposal || p.error || "";
          return `- **${p.label}** (${providerDisplayName(p.provider)}): [${friendlyStatus(p.status)}] ${prop}`;
        })
      ].join("\n");
      try {
        await navigator.clipboard.writeText(lines);
        toast("Summary copied!", "ok");
      } catch (_) {
        toast("Copy failed", "err");
      }
    });
    document.getElementById("rtDownloadTranscriptBtn")?.addEventListener("click", () => {
      const md = d.transcript && d.transcript.trim() ? d.transcript : buildFallbackTranscript(d);
      downloadTextFile(`${d.room_id || d.name || "roundtable"}.md`, md);
    });
    document.getElementById("rtCopyTranscriptBtn")?.addEventListener("click", async () => {
      const md = d.transcript && d.transcript.trim() ? d.transcript : buildFallbackTranscript(d);
      try {
        await navigator.clipboard.writeText(md);
        toast("Transcript copied!", "ok");
      } catch (_) {
        toast("Copy failed", "err");
      }
    });

    container.querySelectorAll("[data-read-agent]").forEach(btn => {
      btn.addEventListener("click", () => {
        const p = participants.find(x => x.id === btn.dataset.readAgent);
        const r = p ? (p.rounds || [])[p.rounds.length - 1] : null;
        if (!p || !r) return;
        const txt = stripTrailerLines(r.answer || r.error || "");
        const titleEl = document.getElementById("councilExpandTitle");
        const metaEl = document.getElementById("councilExpandMeta");
        const bodyEl = document.getElementById("councilExpandBody");
        if (titleEl) titleEl.textContent = `${p.label} — Final Response (Round ${r.round})`;
        if (metaEl) metaEl.textContent = `${providerDisplayName(p.provider)} · ${r.model || p.model || "default"} · ${friendlyStatus(r.status)}`;
        if (bodyEl) bodyEl.innerHTML = renderMarkdown(txt).html;
        document.getElementById("councilExpandCopyBtn").onclick = async () => {
          try {
            await navigator.clipboard.writeText(r.answer || txt);
            toast("Copied!", "ok");
          } catch (_) {
            toast("Copy failed", "err");
          }
        };
        openModal("councilExpandModal");
      });
    });

    container.querySelectorAll("[data-inspect-agent]").forEach(btn => {
      btn.addEventListener("click", () => {
        state.selectedParticipantId = btn.dataset.inspectAgent;
        state.selectedRound = pickDefaultRound(d);
        state.viewMode = "matrix";
        state.inspectorTab = "answer";
        renderDetail();
      });
    });

    // Matrix + Inspector interactions
    container.querySelectorAll("[data-cell-agent]").forEach(btn => {
      btn.addEventListener("click", () => {
        saveScrollPositions();
        state.selectedParticipantId = btn.dataset.cellAgent;
        state.selectedRound = Number(btn.dataset.cellRound);
        if (state.selectedRound !== roundNums[roundNums.length - 1]) {
          state.followLatest = false;
        }
        const p = participants.find(x => x.id === state.selectedParticipantId);
        const r = p?.rounds?.find(x => Number(x.round) === state.selectedRound);
        if (r?.running && state.inspectorTab === "answer") state.inspectorTab = "tools";
        else if (state.inspectorTab === "positions") state.inspectorTab = r?.running ? "tools" : "answer";
        renderDetail();
      });
    });

    container.querySelectorAll("[data-pill-agent]").forEach(btn => {
      btn.addEventListener("click", () => {
        saveScrollPositions();
        state.selectedParticipantId = btn.dataset.pillAgent;
        renderDetail();
      });
    });

    container.querySelector("#councilMatrix")?.addEventListener("keydown", e => {
      const target = e.target.closest?.("[data-m-row]");
      if (!target) return;
      let r = Number(target.dataset.mRow);
      let c = Number(target.dataset.mCol);
      if (e.key === "ArrowDown") r += 1;
      else if (e.key === "ArrowUp") r -= 1;
      else if (e.key === "ArrowRight") c += 1;
      else if (e.key === "ArrowLeft") c -= 1;
      else return;
      const next = container.querySelector(`[data-m-row="${r}"][data-m-col="${c}"]`);
      if (next) {
        e.preventDefault();
        next.focus();
        next.click();
      }
    });

    container.querySelectorAll("[data-seat-pick]").forEach(btn => {
      btn.addEventListener("click", () => {
        saveScrollPositions();
        state.selectedParticipantId = btn.dataset.seatPick;
        state.inspectorTab = "changes";
        renderDetail();
      });
    });

    container.querySelectorAll("[data-round-head]").forEach(btn => {
      btn.addEventListener("click", () => {
        saveScrollPositions();
        state.selectedRound = Number(btn.dataset.roundHead);
        state.inspectorTab = "positions";
        renderDetail();
      });
    });

    container.querySelectorAll("[data-jump-seat]").forEach(btn => {
      btn.addEventListener("click", () => {
        saveScrollPositions();
        state.selectedParticipantId = btn.dataset.jumpSeat;
        state.selectedRound = Number(btn.dataset.jumpRound);
        state.inspectorTab = "answer";
        renderDetail();
      });
    });

    document.getElementById("councilViewPositionsBtn")?.addEventListener("click", () => {
      saveScrollPositions();
      state.inspectorTab = "positions";
      renderDetail();
    });

    container.querySelectorAll("[data-itab]").forEach(btn => {
      btn.addEventListener("click", () => {
        saveScrollPositions();
        state.inspectorTab = btn.dataset.itab;
        renderDetail();
      });
    });

    document.getElementById("councilPrevRoundBtn")?.addEventListener("click", () => {
      const idx = roundNums.indexOf(state.selectedRound);
      if (idx > 0) {
        saveScrollPositions();
        state.selectedRound = roundNums[idx - 1];
        state.followLatest = false;
        renderDetail();
      }
    });
    document.getElementById("councilNextRoundBtn")?.addEventListener("click", () => {
      const idx = roundNums.indexOf(state.selectedRound);
      if (idx >= 0 && idx < roundNums.length - 1) {
        saveScrollPositions();
        state.selectedRound = roundNums[idx + 1];
        renderDetail();
      }
    });

    document.getElementById("councilFollowToggle")?.addEventListener("change", e => {
      state.followLatest = e.target.checked;
      if (state.followLatest) {
        state.selectedRound = pickDefaultRound(d);
        renderDetail();
      }
    });

    document.getElementById("councilRawToggleBtn")?.addEventListener("click", () => {
      state.showRawDoc = !state.showRawDoc;
      renderDetail();
    });

    container.querySelectorAll("[data-tool-filter]").forEach(btn => {
      btn.addEventListener("click", () => {
        state.toolFilter = btn.dataset.toolFilter;
        renderDetail();
      });
    });
    document.getElementById("councilToolOrderBtn")?.addEventListener("click", () => {
      state.toolNewestFirst = !state.toolNewestFirst;
      renderDetail();
    });
    const tsInput = document.getElementById("councilToolSearch");
    if (tsInput) {
      tsInput.addEventListener("input", () => {
        state.toolSearch = tsInput.value;
        renderDetail();
      });
      if (toolSearchFocused) {
        tsInput.focus();
        if (toolCursor !== null) tsInput.setSelectionRange(toolCursor, toolCursor);
      }
    }

    document.getElementById("councilActAgentSel")?.addEventListener("change", e => {
      state.activityAgentFilter = e.target.value;
      renderDetail();
    });
    document.getElementById("councilActKindSel")?.addEventListener("change", e => {
      state.activityKindFilter = e.target.value;
      renderDetail();
    });
    document.getElementById("councilActErrBtn")?.addEventListener("click", () => {
      state.activityErrorsOnly = !state.activityErrorsOnly;
      renderDetail();
    });

    document.getElementById("councilHeadingJump")?.addEventListener("change", e => {
      const targetId = e.target.value;
      if (!targetId) return;
      const el = document.getElementById(targetId);
      if (el) el.scrollIntoView({ behavior: "smooth", block: "start" });
      e.target.value = "";
    });

    document.getElementById("councilCopyDocBtn")?.addEventListener("click", async () => {
      const txt = state.inspectorTab === "brief" ? (activeR?.brief || "") : (activeR?.answer || "");
      try {
        await navigator.clipboard.writeText(txt);
        toast("Copied to clipboard", "ok");
      } catch (_) {
        toast("Copy failed", "err");
      }
    });

    document.getElementById("councilExpandDocBtn")?.addEventListener("click", () => {
      const isBrief = state.inspectorTab === "brief";
      const raw = isBrief ? (activeR?.brief || "") : (activeR?.answer || "");
      const txt = (!isBrief && !state.showRawDoc) ? stripTrailerLines(raw) : raw;
      const titleEl = document.getElementById("councilExpandTitle");
      const metaEl = document.getElementById("councilExpandMeta");
      const bodyEl = document.getElementById("councilExpandBody");
      if (titleEl) titleEl.textContent = `${activeP?.label || ""} — Round ${state.selectedRound} ${isBrief ? "Prompt" : "Response"}`;
      if (metaEl) metaEl.textContent = `${providerDisplayName(activeP?.provider)} · ${activeR?.model || activeP?.model || "default model"} · ${friendlyStatus(activeR?.status)}`;
      if (bodyEl) bodyEl.innerHTML = renderMarkdown(txt).html;
      document.getElementById("councilExpandCopyBtn").onclick = async () => {
        try {
          await navigator.clipboard.writeText(raw);
          toast("Copied to clipboard", "ok");
        } catch (_) {
          toast("Copy failed", "err");
        }
      };
      openModal("councilExpandModal");
    });

    document.getElementById("councilRetryBtn")?.addEventListener("click", () => fetchAll(true));

    document.getElementById("councilStopBtn")?.addEventListener("click", async () => {
      if (!confirm("Stop all currently running agents in this debate?")) return;
      try {
        const res = await fetch("/api/council/stop", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ id: d.id })
        });
        const out = await res.json();
        if (res.ok && out.ok) toast(`Stopped ${out.stopped} running agent(s)`, "ok");
        else toast(out.detail || out.error || "Nothing stopped", "warn");
        fetchAll(true);
      } catch (_) {
        toast("Failed to stop session", "err");
      }
    });

    const noteInput = document.getElementById("councilNoteInput");
    if (noteInput) {
      noteInput.addEventListener("input", () => { state.noteDraft = noteInput.value; });
      if (noteWasFocused) {
        noteInput.focus();
        if (noteCursor !== null) noteInput.setSelectionRange(noteCursor, noteCursor);
      }
    }
    document.getElementById("councilNoteForm")?.addEventListener("submit", async e => {
      e.preventDefault();
      const text = (state.noteDraft || "").trim();
      if (!text) return;
      try {
        const res = await fetch("/api/council/note", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ id: d.id, text })
        });
        const out = await res.json();
        if (res.ok && out.ok) {
          state.noteDraft = "";
          toast("Note sent to room inbox", "ok");
          fetchDetail(d.id, true, false);
        } else {
          toast(out.error || "Failed to send note", "err");
        }
      } catch (_) {
        toast("Failed to send note", "err");
      }
    });

    restoreScrollPositions();
  }

  function totalSecFmt(sec) {
    return sec ? fmtDuration(sec) : "—";
  }

  async function fetchDetail(id, force = false, resetSelection = false) {
    if (!id) return;
    try {
      const res = await fetch(`/api/council/session?id=${encodeURIComponent(id)}`);
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      if (state.selectedSessionId !== id) return;
      state.fetchError = null;
      state.lastUpdatedAt = Date.now();
      const sig = JSON.stringify([
        data.changed_ts, data.outcome, data.outcome_reason, data.live, data.working,
        (data.participants || []).map(p => [
          p.id, p.status, p.model, p.cost_usd, p.steps_total, p.error_steps,
          p.proposal, p.rounds_completed, p.latest_step?.state, p.latest_step?.text,
          (p.rounds || []).map(r => [r.round, r.status, r.answer?.length || 0, r.steps_total, r.error_steps])
        ]),
        (data.user_notes || []).length,
        data.report?.length || 0,
        (data.open_objections || []).length,
        (data.evidence_ledger || []).length,
        (data.evidence_rejections || []).length,
        (data.events || []).length
      ]);
      if (resetSelection) {
        state.selectedRound = pickDefaultRound(data);
        const firstP = (data.participants || [])[0];
        state.selectedParticipantId = firstP?.id || null;
        const r = firstP?.rounds?.find(x => Number(x.round) === state.selectedRound);
        state.inspectorTab = r?.running ? "tools" : "answer";
      } else if (state.followLatest && data.live) {
        state.selectedRound = pickDefaultRound(data);
      }
      if (force || resetSelection || sig !== state.lastDetailSig) {
        state.detail = data;
        state.lastDetailSig = sig;
        renderDetail();
      }
    } catch (err) {
      state.fetchError = `Refresh failed (${err.message || "network error"})`;
      if (state.detail) renderDetail();
    }
  }

  async function fetchAll(force = false) {
    if (state.inFlight && !force) return;
    state.inFlight = true;
    if (force) {
      beginFetch();
      setStatus(loadingPill("Refreshing debates…"), "council");
    }
    try {
      const res = await fetch("/api/council/sessions");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      state.fetchError = null;
      state.lastUpdatedAt = Date.now();
      state.sessions = data.sessions || [];
      state.kpis = data.kpis || {};

      let resetSel = false;
      const hashId = readSessionFromHash();
      if (!state.selectedSessionId && state.sessions.length) {
        const match = hashId && state.sessions.find(s => s.id === hashId);
        state.selectedSessionId = match ? match.id : state.sessions[0].id;
        setSessionHash(state.selectedSessionId);
        resetSel = true;
      } else if (state.selectedSessionId && !state.sessions.some(s => s.id === state.selectedSessionId)) {
        state.selectedSessionId = state.sessions[0]?.id || null;
        state.detail = null;
        if (state.selectedSessionId) setSessionHash(state.selectedSessionId);
        resetSel = Boolean(state.selectedSessionId);
      }

      const listSig = JSON.stringify(
        state.sessions.map(s => [s.id, s.changed_ts, s.live, s.outcome, s.rounds_completed, s.cost_usd, s.tokens?.total])
      );
      if (force || listSig !== state.lastListSig) {
        state.lastListSig = listSig;
        renderSessionList();
      }
      if (state.selectedSessionId) {
        await fetchDetail(state.selectedSessionId, force, resetSel);
      } else {
        renderDetail();
      }
      const liveTxt = (state.kpis.live_sessions || 0) > 0
        ? `${state.kpis.live_sessions} live · ${state.kpis.active_agents} working`
        : `${state.sessions.length} session(s) ready`;
      setStatus(liveTxt, "council");
    } catch (err) {
      state.fetchError = `Refresh failed (${err.message || "network error"})`;
      setStatus("Disconnected — retrying…", "council");
      if (state.detail) renderDetail();
    } finally {
      state.inFlight = false;
      if (force) endFetch();
    }
  }

  function syncPolling() {
    if (state.timer) { clearInterval(state.timer); state.timer = null; }
    const liveOn = document.getElementById("councilLiveToggle")?.checked;
    if (window.Hub.isTab("council") && liveOn) {
      state.timer = setInterval(() => fetchAll(false), 3000);
    }
  }

  function bindControls() {
    document.querySelectorAll("[data-council-filter]").forEach(btn => {
      btn.addEventListener("click", () => {
        state.typeFilter = btn.dataset.councilFilter;
        document.querySelectorAll("[data-council-filter]").forEach(b => {
          b.setAttribute("aria-selected", String(b === btn));
        });
        renderSessionList();
      });
    });
    document.getElementById("councilLiveOnlyToggle")?.addEventListener("change", e => {
      state.liveOnly = e.target.checked;
      renderSessionList();
    });
    document.getElementById("councilRailToggleBtn")?.addEventListener("click", () => {
      state.railCollapsed = !state.railCollapsed;
      document.getElementById("councilLayout")?.classList.toggle("is-rail-collapsed", state.railCollapsed);
    });
    document.getElementById("councilSearch")?.addEventListener("input", e => {
      state.search = e.target.value;
      renderSessionList();
    });
    document.getElementById("councilLiveToggle")?.addEventListener("change", syncPolling);
    document.getElementById("councilRefreshBtn")?.addEventListener("click", () => fetchAll(true));
  }

  window.Hub.registerTab("council", {
    onActivate(firstLoad) {
      if (firstLoad) bindControls();
      fetchAll(true);
      syncPolling();
    },
    onDeactivate() {
      saveScrollPositions();
      if (state.timer) { clearInterval(state.timer); state.timer = null; }
    }
  });
})();
