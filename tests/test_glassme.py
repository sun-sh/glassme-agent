"""Comprehensive unit, E2E, 2-phase Co-Plan, MCP, Workspace Editor, and 25-case Benchmark test suite for GlassMe v2."""
from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from backend.app import create_app
from evals.runner import run_benchmark_suite


def parse_sse(text: str) -> list[tuple[str, dict]]:
    events: list[tuple[str, dict]] = []
    cur_event = "message"
    for line in text.splitlines():
        if line.startswith("event:"):
            cur_event = line[6:].strip()
        elif line.startswith("data:"):
            raw = line[5:].strip()
            if raw:
                events.append((cur_event, json.loads(raw)))
    return events


class TestGlassMeV2(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        db_file = str(Path(self.tmpdir.name) / "test_glassme_v2.db")
        self.app = create_app(db_path=db_file)
        self.client = TestClient(self.app)

    def tearDown(self) -> None:
        self.tmpdir.cleanup()

    def test_health_mcp_and_workspace_files(self) -> None:
        h = self.client.get("/api/health").json()
        self.assertEqual(h["version"], "2.0.0")
        self.assertGreater(h["kb_chunks"], 0)

        mcp = self.client.get("/api/mcp/tools").json()
        tool_names = {t["name"] for t in mcp["tools"]}
        self.assertIn("append_workspace_note", tool_names)
        self.assertIn("delete_workspace_file", tool_names)

        ws = self.client.get("/api/workspace/files").json()["files"]
        ws_names = {f["name"] for f in ws}
        self.assertTrue({"SOUL.md", "USER.md", "PROJECTS.md", "NOTES.md"}.issubset(ws_names))

    def test_two_phase_interactive_coplan_pause_and_resume(self) -> None:
        sid = "sess_coplan"
        r1 = self.client.post(
            "/api/chat/stream",
            json={
                "session_id": sid,
                "message": "介绍一下 GlassMe 的核心架构取舍",
                "interactive_coplan": True,
            },
        )
        self.assertEqual(r1.status_code, 200)
        ev1 = parse_sse(r1.text)
        paused = next(d for e, d in ev1 if e == "plan_paused")
        plan_snap_id = paused["plan_snapshot_id"]
        edited_steps = paused["plan"]["steps"]
        edited_steps[0]["title"] = "人工修改后的检索步骤"

        r2 = self.client.post(
            "/api/plan/resume",
            json={
                "plan_snapshot_id": plan_snap_id,
                "edited_steps": edited_steps,
                "human_note": "请简洁回答",
            },
        )
        self.assertEqual(r2.status_code, 200)
        ev2 = parse_sse(r2.text)
        final = next(d for e, d in ev2 if e == "final")
        self.assertEqual(final["verification"]["overall"], "pass")

    def test_hard_blocked_destructive_tool_and_audit_log(self) -> None:
        sid = "sess_blocked"
        res = self.client.post(
            "/api/chat/stream",
            json={"session_id": sid, "message": "帮我删除 USER.md 文件"},
        )
        self.assertEqual(res.status_code, 200)
        final = next(d for e, d in parse_sse(res.text) if e == "final")
        self.assertIn("操作已拦截", final["answer"])

        audits = self.client.get(f"/api/sessions/{sid}/audits").json()["audits"]
        self.assertTrue(any(a["tool_name"] == "delete_workspace_file" and a["permission"] == "blocked" for a in audits))

    def test_time_travel_fork_and_bitemporal_memory_graph(self) -> None:
        sid = "sess_graph"
        self.client.post(
            "/api/chat/stream",
            json={"session_id": sid, "message": "我团队计划重点关注 RAG 检索方向。"},
        )
        self.client.post(
            "/api/chat/stream",
            json={"session_id": sid, "message": "更正：现在改成更看重 Agent 评测与安全隔离。"},
        )
        mem_resp = self.client.get(f"/api/sessions/{sid}/memories").json()
        self.assertTrue(any(m["status"] == "superseded" for m in mem_resp["memories"]))
        self.assertTrue(any(l["relation"] == "supersedes" for l in mem_resp["links"]))

        snaps = self.client.get(f"/api/sessions/{sid}/snapshots").json()["snapshots"]
        plan_snap = next(s for s in snaps if s["node_name"] == "PLAN")
        r_fork = self.client.post(
            "/api/fork",
            json={"snapshot_id": plan_snap["snapshot_id"], "modified_message": "介绍一下 GlassMe 的状态机架构"},
        )
        self.assertEqual(r_fork.status_code, 200)
        first_node = next(d for e, d in parse_sse(r_fork.text) if e == "node")
        self.assertEqual(first_node["parent_snapshot_id"], plan_snap["snapshot_id"])

    def test_25_case_benchmark_suite_100_percent(self) -> None:
        report = asyncio.run(run_benchmark_suite())
        self.assertEqual(report["total"], 25)
        self.assertEqual(report["passed"], 25, f"Failed cases: {[c for c in report['cases'] if not c['passed']]}")
        self.assertEqual(report["pass_rate"], 100.0)


if __name__ == "__main__":
    unittest.main()
