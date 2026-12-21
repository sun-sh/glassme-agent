# GlassMe — Local-First Glass-Box Personal Agent Runtime

**GlassMe** 是一个轻量、本地优先、完全可审计的个人智能体（Personal Agent）运行时与控制平面。

针对当前个人智能体普遍存在的四大工程顽疾——**黑盒记忆不可审计、对话诱导导致的记忆迎合污染（Persistent Sycophancy）、长链路不可控与难以调试、写操作越权风险**——GlassMe 提供了一套零重型依赖、状态完全透明的参考实现与可复用引擎：

- **手写 5 节点可控状态机（`PLAN → ACT → VERIFY → COMMIT_GATE`）**：不依赖黑盒编排框架，每个节点生成不可变 SQLite 快照，原生支持 **Time-Travel Fork（单步时光倒流与分支重跑）**（参考 CHI 2025 *AGDebugger*）。
- **协同规划交互（Co-Planning）**：复杂任务先输出 `AGENT` / `HUMAN` 职责清晰的可编辑计划卡片，在信息不足时主动触发 `ask_user` 澄清而非盲目猜测（参考 CHI 2026 Best Paper *Cocoa* 与 *KnowU-Bench*）。
- **零隐藏状态记忆与写入守门员（Glass-Box Memory + Commit Gate）**：采用纯 Markdown + SQLite 架构，每条记忆强制标注**归属主体（`visitor` / `third_party` / `owner_self`）**、**来源溯源（`provenance`）**与**双时态有效期（`valid_from` / `valid_to`）**，通过独立的 `Commit Gate` 拦截对话篡改与迎合污染（参考 *OpenClaw*、*Zep/Graphiti*、*PersonaMem-v2*、*PASB*）。
- **后端权限硬隔离与 4 维实时校验**：只读工具与受控写操作在后端严格分层（写操作强制生成草稿挂起等待人工确认），每轮输出实时执行事实溯源、偏好归属、指令与打扰控制（`Act / Silent / Stop`）及安全边界校验（参考 *OpenAgentSafety, ICLR 2026*）。
- **内置 4 项回归压测与零 Token 回放**：支持无 API Key 本地确定性运行与零成本交互式 Replay，开箱即可验证核心边界。

---

## 快速启动

```bash
# 1. 安装依赖
pip install -r requirements.txt

# 2. 启动服务（未配置 API Key 时自动启用本地确定性状态机）
uvicorn backend.app:app --reload --port 8000
```

浏览器访问 `http://127.0.0.1:8000` 即可打开左右分屏控制平面。

### 接入 OpenAI 兼容模型（可选）

```bash
cp .env.example .env
# 在 .env 中填入 OPENAI_API_KEY、OPENAI_BASE_URL 与 OPENAI_MODEL
```

---

## 知识库配置

编辑 `knowledge/` 下的 Markdown 文件即可接入你的私有领域知识、工作流记录与能力边界：
- `knowledge/profile.md`：主体画像、工作原则与不可逾越的事实边界。
- `knowledge/projects.md`：核心项目、架构取舍与可验证指标。
- `knowledge/skills.md`：技术栈与领域能力清单。

---

## 自动化测试

```bash
python3 -m unittest discover -s tests -v
```

---

## 架构目录

```text
glassme-agent/
├── backend/
│   ├── app.py            # FastAPI + SSE 事件流 + IP 限流 + 静态控制平面托管
│   ├── engine.py         # 5 节点状态机（PLAN / ACT / VERIFY / COMMIT_GATE）+ Time-Travel Fork
│   ├── db.py             # SQLite 双时态记忆表 + 不可变快照分叉树 + 写审批草稿表
│   ├── kb.py             # Markdown 切片 + BM25/CJK 混合检索（显式出处 ID）
│   ├── tools.py          # 权限分级工具集（3 只读 + 1 受控写草稿）
│   ├── memory_gate.py    # Memory Commit Gate（归属隔离 / 防迎合拦截 / 双时态覆盖 / Stop 规则）
│   ├── verifier.py       # 4 维实时 Guardrail & Eval 校验器
│   ├── llm_client.py     # 可选 OpenAI 兼容异步客户端
│   └── replays.py        # 4 项基准回归压测回放剧本
├── frontend/             # 零构建依赖的左右分屏控制平面（Trace & Fork / Memory / Eval）
├── knowledge/            # 本地优先 Markdown 知识库
├── docs/                 # 架构取舍与 Bad Case 工程复盘
└── tests/                # 单元测试与端到端 API / SSE / Fork 回归套件
```

## License

MIT
