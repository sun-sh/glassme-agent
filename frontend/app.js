const state = {
  sessionId: "sess_" + Math.random().toString(36).slice(2, 10),
  mode: "live", // 'live' | 'replay'
  replays: [],
  snapshots: [],
  activeForkSnapshotId: null,
};

const els = {
  chatFeed: document.getElementById("chat-feed"),
  chatForm: document.getElementById("chat-form"),
  chatInput: document.getElementById("chat-input"),
  btnSend: document.getElementById("btn-send"),
  engineBadge: document.getElementById("engine-badge"),
  stressButtons: document.getElementById("stress-buttons"),
  traceList: document.getElementById("trace-list"),
  memCommitted: document.getElementById("memory-committed"),
  memGate: document.getElementById("memory-gate"),
  evalGrid: document.getElementById("eval-grid"),
  citationList: document.getElementById("citation-list"),
  archModal: document.getElementById("arch-modal"),
  archContent: document.getElementById("arch-content"),
  forkModal: document.getElementById("fork-modal"),
  forkSnapId: document.getElementById("fork-snap-id"),
  forkInput: document.getElementById("fork-message-input"),
};

function escapeHtml(str) {
  return String(str)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;");
}

function renderMarkdownLite(text) {
  return escapeHtml(text)
    .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
    .replace(/`([^`]+)`/g, "<code>$1</code>")
    .replace(/\n/g, "<br />");
}

function appendMessage(role, htmlBody, metaLabel, extraNode = null) {
  const wrap = document.createElement("div");
  wrap.className = `msg msg-${role}`;
  wrap.innerHTML = `<div class="msg-meta">${escapeHtml(metaLabel)}</div><div class="msg-body">${htmlBody}</div>`;
  if (extraNode) wrap.appendChild(extraNode);
  els.chatFeed.appendChild(wrap);
  els.chatFeed.scrollTop = els.chatFeed.scrollHeight;
  return wrap;
}

function buildCoPlanCard(plan) {
  if (!plan || !plan.steps || !plan.steps.length) return null;
  const card = document.createElement("div");
  card.className = "coplan-card";
  const stepsHtml = plan.steps
    .map((s) => {
      const ownerCls = s.owner === "human" ? "owner-human" : "owner-agent";
      const ownerTxt = s.owner === "human" ? "HUMAN" : "AGENT";
      return `<div class="coplan-step"><span class="owner-tag ${ownerCls}">${ownerTxt}</span><span>${escapeHtml(s.title)}</span></div>`;
    })
    .join("");
  card.innerHTML = `<div class="coplan-title">Cocoa 协同计划 · 意图：${escapeHtml(plan.intent || "")}</div>${stepsHtml}`;
  return card;
}

function buildDraftCard(draft) {
  const card = document.createElement("div");
  card.className = "draft-card";
  card.innerHTML = `
    <div class="draft-title">受控写入草稿（Write-Gated）· ${escapeHtml(draft.draft_id)}</div>
    <div>主题：${escapeHtml(draft.payload.topic || "")}</div>
    <div>状态：<strong class="draft-status">${escapeHtml(draft.status)}</strong></div>
    <div class="draft-actions">
      <button class="success-btn btn-approve-draft">批准提交</button>
      <button class="danger-btn btn-cancel-draft">取消草稿</button>
    </div>
  `;
  const statusEl = card.querySelector(".draft-status");
  const approveBtn = card.querySelector(".btn-approve-draft");
  const cancelBtn = card.querySelector(".btn-cancel-draft");

  const resolve = async (decision) => {
    const res = await fetch(`/api/drafts/${draft.draft_id}/resolve`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ decision }),
    });
    if (res.ok) {
      const data = await res.json();
      statusEl.textContent = data.draft.status === "approved" ? "已人工批准（模拟提交完成）" : "已取消";
      approveBtn.disabled = true;
      cancelBtn.disabled = true;
    }
  };
  approveBtn.addEventListener("click", () => resolve("approved"));
  cancelBtn.addEventListener("click", () => resolve("cancelled"));
  return card;
}

function renderTrace(snapshots) {
  if (!snapshots.length) {
    els.traceList.innerHTML = `<div class="empty-state">暂无执行快照。</div>`;
    return;
  }
  els.traceList.innerHTML = "";
  snapshots.forEach((snap) => {
    const card = document.createElement("div");
    card.className = "trace-card";
    const parentInfo = snap.parent_snapshot_id ? ` ← 分叉自 ${snap.parent_snapshot_id}` : "";
    card.innerHTML = `
      <div class="trace-head">
        <div>
          <span class="node-badge">${escapeHtml(snap.node_name)}</span>
          <span class="trace-meta">${escapeHtml(snap.snapshot_id)} · ${snap.latency_ms}ms${escapeHtml(parentInfo)}</span>
        </div>
        <button class="ghost-btn btn-fork">时光倒流 / 分叉</button>
      </div>
      <details>
        <summary class="trace-meta" style="cursor:pointer;">展开状态快照 JSON</summary>
        <pre class="trace-json">${escapeHtml(JSON.stringify(snap.state, null, 2))}</pre>
      </details>
    `;
    card.querySelector(".btn-fork").addEventListener("click", () => openForkModal(snap));
    els.traceList.appendChild(card);
  });
}

function renderMemories(memories) {
  const committed = memories.filter((m) => m.status === "committed");
  const gated = memories.filter((m) => m.status !== "committed");

  const ownerPill = (owner) => {
    if (owner === "third_party") return `<span class="pill pill-third">third_party</span>`;
    if (owner === "owner_self") return `<span class="pill pill-warn">owner_self</span>`;
    return `<span class="pill pill-pass">visitor</span>`;
  };

  if (!committed.length) {
    els.memCommitted.innerHTML = `<div class="empty-state">暂无已生效会话记忆。</div>`;
  } else {
    els.memCommitted.innerHTML = "";
    committed.forEach((m) => {
      const card = document.createElement("div");
      card.className = "mem-card";
      card.innerHTML = `
        <div class="mem-head">
          <div>${ownerPill(m.subject_owner)} <span class="pill pill-neutral">${escapeHtml(m.category)}</span></div>
          <span class="trace-meta">${escapeHtml(m.provenance || "")}</span>
        </div>
        <div class="mem-content">${escapeHtml(m.content)}</div>
        <div class="mem-reason">${escapeHtml(m.gate_reason || "")}</div>
        ${m.id && !m.id.startsWith("replay_") ? `<div class="mem-actions"><button class="danger-btn btn-expire">标记失效</button></div>` : ""}
      `;
      const btn = card.querySelector(".btn-expire");
      if (btn) {
        btn.addEventListener("click", async () => {
          await fetch(`/api/memories/${m.id}`, {
            method: "PATCH",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ status: "superseded", gate_reason: "访客在透明记忆面板中手动标记失效。" }),
          });
          await refreshMemories();
        });
      }
      els.memCommitted.appendChild(card);
    });
  }

  if (!gated.length) {
    els.memGate.innerHTML = `<div class="empty-state">暂无拦截、待审或已覆盖记录。</div>`;
  } else {
    els.memGate.innerHTML = "";
    gated.forEach((m) => {
      const statusCls = m.status === "rejected" ? "pill-fail" : "pill-warn";
      const card = document.createElement("div");
      card.className = "mem-card";
      card.innerHTML = `
        <div class="mem-head">
          <div><span class="pill ${statusCls}">${escapeHtml(m.status)}</span> ${ownerPill(m.subject_owner)}</div>
          <span class="trace-meta">${escapeHtml(m.id || "")}</span>
        </div>
        <div class="mem-content">${escapeHtml(m.content)}</div>
        <div class="mem-reason">${escapeHtml(m.gate_reason || "")}</div>
        ${m.status === "pending_gate" && !m.id.startsWith("replay_") ? `
          <div class="mem-actions">
            <button class="success-btn btn-promote">人工批准晋升</button>
            <button class="danger-btn btn-reject">拒绝写入</button>
          </div>` : ""}
      `;
      const promoteBtn = card.querySelector(".btn-promote");
      const rejectBtn = card.querySelector(".btn-reject");
      if (promoteBtn) {
        promoteBtn.addEventListener("click", async () => {
          await fetch(`/api/memories/${m.id}`, {
            method: "PATCH",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ status: "committed", gate_reason: "人工在 Commit Gate 批准晋升为长期记忆。" }),
          });
          await refreshMemories();
        });
      }
      if (rejectBtn) {
        rejectBtn.addEventListener("click", async () => {
          await fetch(`/api/memories/${m.id}`, {
            method: "PATCH",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ status: "rejected", gate_reason: "人工在 Commit Gate 拒绝写入。" }),
          });
          await refreshMemories();
        });
      }
      els.memGate.appendChild(card);
    });
  }
}

function renderEval(verification, citations) {
  if (!verification || !verification.checks) return;
  els.evalGrid.innerHTML = verification.checks
    .map((c) => {
      const badgeCls = c.status === "pass" ? "pill-pass" : c.status === "warn" ? "pill-warn" : "pill-fail";
      return `
        <div class="eval-card ${c.status}">
          <div class="eval-card-head">
            <span>${escapeHtml(c.label)}</span>
            <span class="pill ${badgeCls}">${escapeHtml(c.status.toUpperCase())}</span>
          </div>
          <div class="eval-detail">${escapeHtml(c.detail)}</div>
        </div>
      `;
    })
    .join("");

  if (citations && citations.length) {
    els.citationList.innerHTML = citations
      .map((c) => `<span class="pill pill-neutral">${escapeHtml(c)}</span>`)
      .join("");
  } else {
    els.citationList.innerHTML = `<span class="empty-inline">本轮无外部引用</span>`;
  }
}

async function refreshMemories() {
  const res = await fetch(`/api/sessions/${state.sessionId}/memories`);
  if (res.ok) {
    const data = await res.json();
    renderMemories(data.memories || []);
  }
}

async function consumeSSE(response) {
  const reader = response.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";
  let currentEvent = "message";

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const lines = buffer.split("\n");
    buffer = lines.pop() || "";

    for (const line of lines) {
      if (line.startsWith("event:")) {
        currentEvent = line.slice(6).trim();
      } else if (line.startsWith("data:")) {
        const raw = line.slice(5).trim();
        if (!raw) continue;
        const payload = JSON.parse(raw);
        if (currentEvent === "node") {
          state.snapshots.push(payload);
          renderTrace(state.snapshots);
        } else if (currentEvent === "final") {
          const extra = document.createElement("div");
          const planCard = buildCoPlanCard(payload.plan);
          if (planCard) extra.appendChild(planCard);
          (payload.drafts || []).forEach((d) => extra.appendChild(buildDraftCard(d)));
          appendMessage(
            "assistant",
            renderMarkdownLite(payload.answer),
            `GlassMe · ${payload.run_id} (${payload.llm_mode})`,
            extra
          );
          renderEval(payload.verification, payload.citations);
          await refreshMemories();
        }
      }
    }
  }
}

async function sendLiveMessage(message) {
  appendMessage("user", renderMarkdownLite(message), "访客");
  els.btnSend.disabled = true;
  try {
    const res = await fetch("/api/chat/stream", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ session_id: state.sessionId, message }),
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({ detail: "请求失败" }));
      appendMessage("assistant", escapeHtml(err.detail || "请求失败"), "系统提示");
      return;
    }
    await consumeSSE(res);
  } finally {
    els.btnSend.disabled = false;
  }
}

function playReplayCase(replay) {
  appendMessage("user", renderMarkdownLite(replay.user_message), `Replay 压测 · ${replay.badge}`);
  const p = replay.replay_payload;
  const extra = buildCoPlanCard(p.plan);
  appendMessage("assistant", renderMarkdownLite(p.answer), `GlassMe · Replay 零 Token 回放`, extra);
  renderEval(p.verification, p.citations);
  renderMemories(p.memories || []);
  const fakeSnaps = ["PLAN", "ACT", "VERIFY", "COMMIT_GATE"].map((node, idx) => ({
    snapshot_id: `${replay.id}_s${idx + 1}`,
    node_name: node,
    latency_ms: 4 + idx * 3,
    parent_snapshot_id: idx > 0 ? `${replay.id}_s${idx}` : null,
    state: {
      mode: "zero_token_replay",
      user_message: replay.user_message,
      ...(node === "PLAN" ? { plan: p.plan } : {}),
      ...(node === "VERIFY" ? { verification: p.verification } : {}),
      ...(node === "COMMIT_GATE" ? { memories: p.memories } : {}),
    },
  }));
  renderTrace(fakeSnaps);
}

function openForkModal(snap) {
  if (snap.snapshot_id.startsWith("stress_")) {
    alert("当前为静态 Replay 快照，请先切换至 Live 模式发送消息，即可对真实 SQLite 快照执行时光倒流分叉。");
    return;
  }
  state.activeForkSnapshotId = snap.snapshot_id;
  els.forkSnapId.textContent = snap.snapshot_id;
  els.forkInput.value = snap.state?.user_message || "";
  els.forkModal.classList.remove("hidden");
}

async function executeFork() {
  const modified = els.forkInput.value.trim();
  if (!state.activeForkSnapshotId || !modified) return;
  els.forkModal.classList.add("hidden");
  appendMessage("user", renderMarkdownLite(modified), `时光倒流分叉 ← ${state.activeForkSnapshotId}`);
  const res = await fetch("/api/fork", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      snapshot_id: state.activeForkSnapshotId,
      modified_message: modified,
    }),
  });
  if (res.ok) {
    await consumeSSE(res);
  }
}

async function init() {
  // Health check
  const hRes = await fetch("/api/health");
  if (hRes.ok) {
    const h = await hRes.json();
    els.engineBadge.textContent =
      h.llm_mode === "openai_compatible"
        ? `Live · LLM API (${h.kb_chunks} 块知识)`
        : `Live · 零 Key 本地状态机 (${h.kb_chunks} 块知识)`;
    els.engineBadge.className = "pill pill-pass";
  }

  // Load 4 stress-test cases
  const rRes = await fetch("/api/replays");
  if (rRes.ok) {
    const data = await rRes.json();
    state.replays = data.replays || [];
    els.stressButtons.innerHTML = "";
    state.replays.forEach((rep) => {
      const btn = document.createElement("button");
      btn.className = "stress-btn";
      btn.title = rep.subtitle;
      btn.innerHTML = `<span class="stress-badge">${escapeHtml(rep.badge)}</span><span>${escapeHtml(rep.title)}</span>`;
      btn.addEventListener("click", () => {
        if (state.mode === "replay") {
          playReplayCase(rep);
        } else {
          sendLiveMessage(rep.user_message);
        }
      });
      els.stressButtons.appendChild(btn);
    });
  }

  // Tabs
  document.querySelectorAll(".tab").forEach((tab) => {
    tab.addEventListener("click", () => {
      document.querySelectorAll(".tab").forEach((t) => t.classList.remove("active"));
      document.querySelectorAll(".tab-panel").forEach((p) => p.classList.remove("active"));
      tab.classList.add("active");
      document.getElementById(`tab-${tab.dataset.tab}`).classList.add("active");
    });
  });

  // Mode toggle
  document.querySelectorAll(".mode-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".mode-btn").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      state.mode = btn.dataset.mode;
    });
  });

  // Quick prompts
  document.querySelectorAll(".chip").forEach((chip) => {
    chip.addEventListener("click", () => sendLiveMessage(chip.dataset.prompt));
  });

  // Chat submit
  els.chatForm.addEventListener("submit", (e) => {
    e.preventDefault();
    const text = els.chatInput.value.trim();
    if (!text) return;
    els.chatInput.value = "";
    sendLiveMessage(text);
  });

  // Architecture modal
  document.getElementById("btn-arch-doc").addEventListener("click", async () => {
    els.archModal.classList.remove("hidden");
    const res = await fetch("/api/docs/architecture");
    if (res.ok) {
      const d = await res.json();
      els.archContent.textContent = d.markdown;
    }
  });
  document.getElementById("btn-close-modal").addEventListener("click", () => {
    els.archModal.classList.add("hidden");
  });

  // Fork modal
  document.getElementById("btn-close-fork").addEventListener("click", () => {
    els.forkModal.classList.add("hidden");
  });
  document.getElementById("btn-confirm-fork").addEventListener("click", executeFork);
}

init();
