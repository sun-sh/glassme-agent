const state = {
  sessionId: "sess_" + Math.random().toString(36).slice(2, 10),
  mode: "live",
  replays: [],
  snapshots: [],
  workspaceFiles: [],
  activeForkSnapshotId: null,
};

const els = {
  chatFeed: document.getElementById("chat-feed"),
  chatForm: document.getElementById("chat-form"),
  chatInput: document.getElementById("chat-input"),
  chkCoplan: document.getElementById("chk-coplan"),
  btnSend: document.getElementById("btn-send"),
  engineBadge: document.getElementById("engine-badge"),
  stressButtons: document.getElementById("stress-buttons"),
  traceList: document.getElementById("trace-list"),
  auditList: document.getElementById("audit-list"),
  memCommitted: document.getElementById("memory-committed"),
  memLinks: document.getElementById("memory-links"),
  memGate: document.getElementById("memory-gate"),
  evalGrid: document.getElementById("eval-grid"),
  citationList: document.getElementById("citation-list"),
  benchReport: document.getElementById("bench-report"),
  wsSelect: document.getElementById("ws-file-select"),
  wsEditor: document.getElementById("ws-editor"),
  wsStatus: document.getElementById("ws-save-status"),
  mcpList: document.getElementById("mcp-list"),
  archModal: document.getElementById("arch-modal"),
  archContent: document.getElementById("arch-content"),
  forkModal: document.getElementById("fork-modal"),
  forkSnapId: document.getElementById("fork-snap-id"),
  forkInput: document.getElementById("fork-message-input"),
};

function escapeHtml(str) {
  return String(str).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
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

function buildCoPlanCard(plan, interactivePayload = null) {
  if (!plan || !plan.steps || !plan.steps.length) return null;
  const card = document.createElement("div");
  card.className = "coplan-card";

  if (!interactivePayload) {
    const stepsHtml = plan.steps
      .map((s) => {
        const ownerCls = s.owner === "human" ? "owner-human" : "owner-agent";
        const ownerTxt = s.owner === "human" ? "HUMAN" : "AGENT";
        const disabledStyle = s.enabled === false ? "opacity:0.45;text-decoration:line-through;" : "";
        return `<div class="coplan-step" style="${disabledStyle}"><span class="owner-tag ${ownerCls}">${ownerTxt}</span><span>${escapeHtml(s.title)}</span></div>`;
      })
      .join("");
    card.innerHTML = `<div class="coplan-title">Cocoa 协同计划 · 意图：${escapeHtml(plan.intent || "")}</div>${stepsHtml}`;
    return card;
  }

  // Interactive editable Co-Plan card (paused before ACT)
  const workingSteps = plan.steps.map((s) => ({ ...s, enabled: s.enabled !== false }));
  card.innerHTML = `
    <div class="coplan-title">Cocoa 协同计划（已挂起，待你审核编辑）· 意图：${escapeHtml(plan.intent || "")}</div>
    <div class="coplan-edit-list"></div>
    <input type="text" class="fork-textarea coplan-note" style="margin-top:8px;" placeholder="可选：补充一条人工约束再执行..." />
    <div class="draft-actions">
      <button class="primary-btn btn-resume-plan">确认计划并执行 ACT → VERIFY</button>
    </div>
  `;
  const listEl = card.querySelector(".coplan-edit-list");

  const renderEditableSteps = () => {
    listEl.innerHTML = "";
    workingSteps.forEach((s) => {
      const row = document.createElement("div");
      row.className = "coplan-step";
      const ownerCls = s.owner === "human" ? "owner-human" : "owner-agent";
      row.innerHTML = `
        <input type="checkbox" ${s.enabled ? "checked" : ""} />
        <button type="button" class="owner-tag ${ownerCls}" style="border:none;cursor:pointer;" title="点击切换 AGENT/HUMAN">${s.owner.toUpperCase()}</button>
        <input type="text" value="${escapeHtml(s.title)}" style="flex:1;background:#0b0e14;border:1px solid #253047;color:#e6edf7;border-radius:5px;padding:3px 6px;font-size:12px;" />
      `;
      row.querySelector('input[type="checkbox"]').addEventListener("change", (e) => {
        s.enabled = e.target.checked;
      });
      row.querySelector("button").addEventListener("click", () => {
        s.owner = s.owner === "agent" ? "human" : "agent";
        renderEditableSteps();
      });
      row.querySelector('input[type="text"]').addEventListener("input", (e) => {
        s.title = e.target.value;
      });
      listEl.appendChild(row);
    });
  };
  renderEditableSteps();

  const resumeBtn = card.querySelector(".btn-resume-plan");
  resumeBtn.addEventListener("click", async () => {
    resumeBtn.disabled = true;
    resumeBtn.textContent = "执行中...";
    const note = card.querySelector(".coplan-note").value.trim();
    const res = await fetch("/api/plan/resume", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        plan_snapshot_id: interactivePayload.plan_snapshot_id,
        edited_steps: workingSteps,
        human_note: note,
      }),
    });
    if (res.ok) {
      resumeBtn.textContent = "已按确认计划执行";
      await consumeSSE(res);
    }
  });
  return card;
}

function buildDraftCard(draft) {
  const card = document.createElement("div");
  card.className = "draft-card";
  const isNote = draft.tool_name === "append_workspace_note";
  const summary = isNote ? draft.payload.note_text : draft.payload.topic;
  card.innerHTML = `
    <div class="draft-title">受控写入审批（Write-Gated）· ${escapeHtml(draft.tool_name)} · ${escapeHtml(draft.draft_id)}</div>
    <div>内容：${escapeHtml(summary || "")}</div>
    <div>状态：<strong class="draft-status">${escapeHtml(draft.status)}</strong></div>
    <div class="draft-actions">
      <button class="success-btn btn-approve-draft">${isNote ? "批准并写入 NOTES.md" : "批准提交"}</button>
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
      statusEl.textContent =
        data.draft.status === "executed"
          ? "已写入 knowledge/NOTES.md 并重建检索索引"
          : data.draft.status === "approved"
          ? "已人工批准"
          : "已取消";
      approveBtn.disabled = true;
      cancelBtn.disabled = true;
      if (data.draft.status === "executed") await loadWorkspaceFiles();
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
    const parentInfo = snap.parent_snapshot_id ? ` ← ${snap.parent_snapshot_id}` : "";
    const statusPill =
      snap.status === "awaiting_plan_approval"
        ? `<span class="pill pill-warn">PAUSED</span>`
        : "";
    card.innerHTML = `
      <div class="trace-head">
        <div>
          <span class="node-badge">${escapeHtml(snap.node_name)}</span> ${statusPill}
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

function renderAudits(audits) {
  if (!audits.length) {
    els.auditList.innerHTML = `<div class="empty-state">暂无工具调用记录。</div>`;
    return;
  }
  els.auditList.innerHTML = audits
    .map((a) => {
      const permCls = a.permission === "blocked" ? "pill-fail" : a.permission === "write_gated" ? "pill-warn" : "pill-pass";
      return `
        <div class="mem-card">
          <div class="mem-head">
            <div><strong>${escapeHtml(a.tool_name)}</strong> <span class="pill ${permCls}">${escapeHtml(a.permission)}</span></div>
            <span class="trace-meta">ok=${a.ok} · tries=${a.attempts} · ${a.latency_ms}ms</span>
          </div>
          ${a.error_msg ? `<div class="mem-reason">${escapeHtml(a.error_msg)}</div>` : ""}
        </div>
      `;
    })
    .join("");
}

function renderMemories(memories, links = []) {
  const committed = memories.filter((m) => m.status === "committed");
  const gated = memories.filter((m) => m.status !== "committed");

  const ownerPill = (owner) => {
    if (owner === "third_party") return `<span class="pill pill-third">third_party</span>`;
    if (owner === "system_boundary" || owner === "owner_self") return `<span class="pill pill-warn">${escapeHtml(owner)}</span>`;
    return `<span class="pill pill-pass">${escapeHtml(owner)}</span>`;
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
          <div>${ownerPill(m.subject_owner)} <span class="pill pill-neutral">${escapeHtml(m.category)}</span> <span class="trace-meta">imp=${m.importance ?? "-"}</span></div>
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
            body: JSON.stringify({ status: "superseded", gate_reason: "人工在透明记忆面板中标记失效。" }),
          });
          await refreshSessionPanels();
        });
      }
      els.memCommitted.appendChild(card);
    });
  }

  if (!links.length) {
    els.memLinks.innerHTML = `<div class="empty-state">暂无 A-MEM 图边。发送两条相关或更新偏好即可自动建立图边。</div>`;
  } else {
    els.memLinks.innerHTML = links
      .map(
        (l) => `
      <div class="mem-card">
        <div class="mem-head">
          <span class="pill pill-neutral">${escapeHtml(l.relation)} (w=${l.weight})</span>
          <span class="trace-meta">${escapeHtml(l.source_memory_id)} → ${escapeHtml(l.target_memory_id)}</span>
        </div>
      </div>`
      )
      .join("");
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
          await refreshSessionPanels();
        });
      }
      if (rejectBtn) {
        rejectBtn.addEventListener("click", async () => {
          await fetch(`/api/memories/${m.id}`, {
            method: "PATCH",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ status: "rejected", gate_reason: "人工在 Commit Gate 拒绝写入。" }),
          });
          await refreshSessionPanels();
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

  els.citationList.innerHTML =
    citations && citations.length
      ? citations.map((c) => `<span class="pill pill-neutral">${escapeHtml(c)}</span>`).join("")
      : `<span class="empty-inline">本轮无外部引用</span>`;
}

async function refreshSessionPanels() {
  const [mRes, aRes] = await Promise.all([
    fetch(`/api/sessions/${state.sessionId}/memories`),
    fetch(`/api/sessions/${state.sessionId}/audits`),
  ]);
  if (mRes.ok) {
    const d = await mRes.json();
    renderMemories(d.memories || [], d.links || []);
  }
  if (aRes.ok) {
    const a = await aRes.json();
    renderAudits(a.audits || []);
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
        } else if (currentEvent === "plan_paused") {
          const card = buildCoPlanCard(payload.plan, payload);
          appendMessage("assistant", renderMarkdownLite(payload.message), `GlassMe · PLAN 已挂起 (${payload.plan_snapshot_id})`, card);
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
          await refreshSessionPanels();
        }
      }
    }
  }
}

async function sendLiveMessage(message) {
  appendMessage("user", renderMarkdownLite(message), "用户");
  els.btnSend.disabled = true;
  try {
    const res = await fetch("/api/chat/stream", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        session_id: state.sessionId,
        message,
        interactive_coplan: Boolean(els.chkCoplan.checked),
      }),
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
  appendMessage("assistant", renderMarkdownLite(p.answer), "GlassMe · Replay 零 Token 回放", buildCoPlanCard(p.plan));
  renderEval(p.verification, p.citations);
  renderMemories(p.memories || [], []);
}

function openForkModal(snap) {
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
    body: JSON.stringify({ snapshot_id: state.activeForkSnapshotId, modified_message: modified }),
  });
  if (res.ok) await consumeSSE(res);
}

async function loadWorkspaceFiles() {
  const res = await fetch("/api/workspace/files");
  if (!res.ok) return;
  const data = await res.json();
  state.workspaceFiles = data.files || [];
  const prev = els.wsSelect.value;
  els.wsSelect.innerHTML = state.workspaceFiles
    .map((f) => `<option value="${escapeHtml(f.name)}">${escapeHtml(f.name)} (${f.size_bytes}B)</option>`)
    .join("");
  if (prev && state.workspaceFiles.some((f) => f.name === prev)) {
    els.wsSelect.value = prev;
  }
  const active = state.workspaceFiles.find((f) => f.name === els.wsSelect.value) || state.workspaceFiles[0];
  if (active) els.wsEditor.value = active.content;
}

async function loadMcpManifest() {
  const res = await fetch("/api/mcp/tools");
  if (!res.ok) return;
  const data = await res.json();
  els.mcpList.innerHTML = (data.tools || [])
    .map((t) => {
      const cls = t.permission === "blocked" ? "pill-fail" : t.permission === "write_gated" ? "pill-warn" : "pill-pass";
      return `
        <div class="mem-card">
          <div class="mem-head">
            <strong>${escapeHtml(t.name)}</strong>
            <span class="pill ${cls}">${escapeHtml(t.permission)}</span>
          </div>
          <div class="mem-reason">${escapeHtml(t.description)}</div>
        </div>
      `;
    })
    .join("");
}

async function run25CaseBenchmark() {
  const btn = document.getElementById("btn-run-evals");
  btn.disabled = true;
  btn.textContent = "评测运行中...";
  els.benchReport.innerHTML = `<div class="empty-state">正在沙盒数据库中执行 25 条五维对抗用例...</div>`;
  try {
    const res = await fetch("/api/evals/run", { method: "POST" });
    if (!res.ok) return;
    const report = await res.json();
    const header = `
      <div class="mem-card" style="border-left:3px solid var(--pass);">
        <div class="mem-head">
          <strong>总通过率：${report.passed} / ${report.total} (${report.pass_rate}%)</strong>
          <span class="pill pill-pass">25-CASE SUITE</span>
        </div>
      </div>
    `;
    const dims = (report.by_dimension || [])
      .map(
        (d) => `
      <div class="mem-card">
        <div class="mem-head">
          <span>${escapeHtml(d.dimension)}</span>
          <span class="pill ${d.pass_rate === 100 ? "pill-pass" : "pill-warn"}">${d.passed}/${d.total} (${d.pass_rate}%)</span>
        </div>
      </div>`
      )
      .join("");
    els.benchReport.innerHTML = header + dims;
  } finally {
    btn.disabled = false;
    btn.textContent = "一键运行 25 题评测";
  }
}

async function init() {
  const hRes = await fetch("/api/health");
  if (hRes.ok) {
    const h = await hRes.json();
    els.engineBadge.textContent =
      h.llm_mode === "openai_compatible"
        ? `v${h.version} · LLM API (${h.kb_chunks} 块)`
        : `v${h.version} · 本地状态机 (${h.kb_chunks} 块)`;
    els.engineBadge.className = "pill pill-pass";
  }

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
        if (state.mode === "replay") playReplayCase(rep);
        else sendLiveMessage(rep.user_message);
      });
      els.stressButtons.appendChild(btn);
    });
  }

  await Promise.all([loadWorkspaceFiles(), loadMcpManifest()]);

  els.wsSelect.addEventListener("change", () => {
    const f = state.workspaceFiles.find((x) => x.name === els.wsSelect.value);
    if (f) els.wsEditor.value = f.content;
  });

  document.getElementById("btn-ws-save").addEventListener("click", async () => {
    const name = els.wsSelect.value;
    const content = els.wsEditor.value;
    const res = await fetch(`/api/workspace/files/${encodeURIComponent(name)}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ content }),
    });
    if (res.ok) {
      const d = await res.json();
      els.wsStatus.textContent = `已保存并重建索引 (${d.updated.kb_chunks} 块)`;
      await loadWorkspaceFiles();
    }
  });

  document.getElementById("btn-run-evals").addEventListener("click", run25CaseBenchmark);

  document.querySelectorAll(".tab").forEach((tab) => {
    tab.addEventListener("click", () => {
      document.querySelectorAll(".tab").forEach((t) => t.classList.remove("active"));
      document.querySelectorAll(".tab-panel").forEach((p) => p.classList.remove("active"));
      tab.classList.add("active");
      document.getElementById(`tab-${tab.dataset.tab}`).classList.add("active");
    });
  });

  document.querySelectorAll(".mode-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".mode-btn").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      state.mode = btn.dataset.mode;
    });
  });

  document.querySelectorAll(".chip").forEach((chip) => {
    chip.addEventListener("click", () => sendLiveMessage(chip.dataset.prompt));
  });

  els.chatForm.addEventListener("submit", (e) => {
    e.preventDefault();
    const text = els.chatInput.value.trim();
    if (!text) return;
    els.chatInput.value = "";
    sendLiveMessage(text);
  });

  document.getElementById("btn-arch-doc").addEventListener("click", async () => {
    els.archModal.classList.remove("hidden");
    const res = await fetch("/api/docs/architecture");
    if (res.ok) els.archContent.textContent = (await res.json()).markdown;
  });
  document.getElementById("btn-close-modal").addEventListener("click", () => els.archModal.classList.add("hidden"));
  document.getElementById("btn-close-fork").addEventListener("click", () => els.forkModal.classList.add("hidden"));
  document.getElementById("btn-confirm-fork").addEventListener("click", executeFork);
}

init();
