# GlassMe — Glass-Box Personal Agent

> **可透视、可分叉、防污染的透明盒个人分身智能体**（个人能力展示工程标杆）

`GlassMe` 是一个面向个人开发者与大模型/Agent 从业者的**高信号能力展示项目**。它摒弃了常见的“聊天框 + 简历 RAG 套壳”，将 2025–2026 年前沿产品教训与顶会论文机制浓缩进一个**零外部数据库运维、30 秒一键启动**的左右分屏透明引擎：

- **左侧 · 对话与协同规划（Cocoa, CHI 2026 Best Paper）**：支持 JD 深度匹配（强制披露短板）、代表项目导览、受控约聊草稿审批（Human-in-the-loop）。
- **右侧 Tab 1 · 执行轨迹与时光倒流（AGDebugger, CHI 2025）**：手写 5 节点状态机（`PLAN → ACT → VERIFY → COMMIT_GATE`），每步保存不可变 SQLite 快照，支持任意节点修改条件分叉重跑。
- **右侧 Tab 2 · 透明记忆库与写入守门员（OpenClaw / Zep / PersonaMem-v2 / PASB）**：零隐藏状态，每条记忆标注 `subject_owner`、`provenance` 与双时态有效期；内置 `Memory Commit Gate` 拦截对话诱导篡改事实。
- **右侧 Tab 3 · 4 项实时红绿灯校验（Guardrail & Eval）**：事实溯源、偏好归属、指令与打扰控制（`Act / Silent / Stop`）、安全与权限隔离。
- **零成本 Replay + 4 个一键顶会压测**：不配 API Key 也能 100% 跑通实时状态机与全部压测剧本，公开部署时防额度被刷爆。

---

## 快速启动（30 秒零依赖运行）

```bash
# 1. 安装轻量依赖（仅 fastapi, uvicorn, pydantic, httpx）
pip install -r requirements.txt

# 2. 一键启动（无需 API Key 即可体验完整状态机、记忆治理、时光倒流与 4 大压测）
uvicorn backend.app:app --reload --port 8000
```

浏览器打开 `http://127.0.0.1:8000` 即可体验。

### 接入真实大模型 API（可选）

复制 `.env.example` 为 `.env` 并填入任意 OpenAI 兼容接口密钥：

```bash
cp .env.example .env
# 编辑 OPENAI_API_KEY / OPENAI_BASE_URL / OPENAI_MODEL
```

未配置 `OPENAI_API_KEY` 时，系统自动使用内置的**零 Key 本地确定性引擎**运行完全相同的 5 节点状态机与 SQLite 持久化逻辑。

---

## 定制成你的个人分身

只需编辑 `knowledge/` 目录下的 3 个纯 Markdown 文件，重启即可生效：
- `knowledge/profile.md`：你的姓名/代号、定位、工程理念与**明确能力边界**（用于防幻觉核验）。
- `knowledge/projects.md`：你的代表项目、架构取舍与可验证成果。
- `knowledge/skills.md`：你的技能矩阵。

---

## 运行自动化测试

```bash
python3 -m unittest discover -s tests -v
```

---

## 项目目录结构

```text
glassme-agent/
├── backend/
│   ├── app.py            # FastAPI + SSE 流式推送 + IP 限流 + 静态前端托管
│   ├── engine.py         # 手写 5 节点状态机（PLAN/ACT/VERIFY/COMMIT_GATE）+ Time-Travel
│   ├── db.py             # SQLite 双时态记忆表 + 不可变快照分叉树 + 写审批草稿表
│   ├── kb.py             # Markdown 切片 + BM25/CJK 混合检索（带出处 ID）
│   ├── tools.py          # 4 个权限分级工具（3 只读 + 1 受控写草稿）
│   ├── memory_gate.py    # Commit Gate（归属隔离 / PASB 防迎合 / 双时态冲突 / Stop 规则）
│   ├── verifier.py       # 4 项实时红绿灯校验器
│   ├── llm_client.py     # 可选 OpenAI 兼容客户端
│   └── replays.py        # 4 个零 Token 交互回放压测剧本
├── frontend/             # 零构建依赖的暗色左右分屏 X-Ray 调试界面
├── knowledge/            # 纯 Markdown 个人档案、项目与技能库
├── docs/                 # 架构取舍与 Bad Case 复盘文档
└── tests/                # 单元测试与端到端 API/SSE/分叉测试
```

## License

MIT
