# GlassMe v2.0 — Local-First Glass-Box Personal Agent Runtime

**GlassMe** 是一个轻量、本地优先、完全可审计的个人智能体（Personal Agent）运行时与控制平面。

针对个人智能体在真实落地中的五大工程瓶颈——**黑盒记忆与迎合污染、偏好归属混淆、执行链路不可干预、写操作越权、缺乏量化回归评测**——GlassMe v2.0 提供了一套零重型依赖、开箱即跑的完整工程实现：

- **两阶段交互式协同规划（Cocoa, CHI 2026 Best Paper）**：支持开启 `Co-Plan 先审后跑`，状态机在 `PLAN` 节点挂起，允许人工编辑步骤、勾选跳过或切换 `AGENT / HUMAN` 归属后再恢复执行。
- **手写 5 节点状态机 + 单步时光倒流（AGDebugger, CHI 2025）**：`PLAN → ACT → VERIFY → COMMIT_GATE` 全程持久化不可变 SQLite 快照树，支持任意节点修改状态分叉重跑。
- **A-MEM 图谱化双时态记忆 + Commit Gate（OpenClaw / Zep / PersonaMem-v2 / PASB）**：
  - 双通道召回（Lane 1 词项相关性 × 30 天时间半衰期衰减 × 重要度；Lane 2 基于 `memory_links` 的 1-hop 关联扩展）。
  - 独立 `MemoryCommitGate` 实现主体归属隔离（`user` / `third_party`）、双时态冲突覆盖（`valid_to` + `supersedes` 图边）与 PASB 防迎合拦截（`taint_level: tainted`）。
- **标准 Tool Registry + MCP 兼容清单 + 权限硬隔离（OpenAgentSafety, ICLR 2026）**：所有工具通过声明式 JSON Schema 注册并暴露 `/api/mcp/tools`，内置超时重试与 SQLite 审计日志；严格分层为 `read_only`、`write_gated`（批准后真实追加写入 `NOTES.md` 并重建索引）与 `blocked`（破坏性删除永久硬拦截）。
- **Claim 级事实校验 + 25 题五维量化评测套件（`evals/`）**：内置 25 条对抗用例覆盖 PersonaMem-v2、PASB、KnowU-Bench、LongMemEval、OpenAgentSafety，支持 CLI 与前端控制平面一键运行并输出各维度通过率。

---

## 快速启动

```bash
pip install -r requirements.txt
uvicorn backend.app:app --reload --port 8000
```

访问 `http://127.0.0.1:8000` 即可使用控制平面（支持在线编辑 `SOUL.md` / `USER.md` / `PROJECTS.md` / `NOTES.md` 并实时重建索引）。

### 接入 OpenAI 兼容模型（可选）

```bash
cp .env.example .env
# 填入 OPENAI_API_KEY / OPENAI_BASE_URL / OPENAI_MODEL
```

配置后自动启用结构化 JSON 规划、记忆抽取与基于证据的回答合成；未配置时自动运行本地确定性状态机。

---

## 运行 25 题五维基准评测与单元测试

```bash
# 运行 25 题五维对抗基准评测（输出 JSON 量化报告）
python3 -m evals.runner

# 运行完整单元与端到端回归测试
python3 -m unittest discover -s tests -v
```

## License

MIT
