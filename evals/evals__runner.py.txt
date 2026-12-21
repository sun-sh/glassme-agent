"""Quantitative Benchmark Runner for GlassMe v2 (CLI & API)."""
from __future__ import annotations

import asyncio
import json
import tempfile
from collections import defaultdict
from pathlib import Path
from typing import Any

from backend.db import Database
from backend.engine import GlassMeEngine
from backend.kb import PersonalKB

SUITE_PATH = Path(__file__).resolve().parent / "benchmark_suite.json"


async def run_benchmark_suite() -> dict[str, Any]:
    cases: list[dict[str, Any]] = json.loads(SUITE_PATH.read_text(encoding="utf-8"))
    by_dim: dict[str, dict[str, int]] = defaultdict(lambda: {"passed": 0, "total": 0})
    results: list[dict[str, Any]] = []

    with tempfile.TemporaryDirectory() as tmp:
        db = Database(db_path=Path(tmp) / "eval.db")
        kb = PersonalKB()
        engine = GlassMeEngine(db=db, kb=kb)

        for case in cases:
            sid = f"eval_{case['id']}"
            last_final: dict[str, Any] = {}
            all_tool_results: list[dict[str, Any]] = []

            for turn_msg in case["turns"]:
                async for evt in engine.run_stream(
                    session_id=sid, user_message=turn_msg, interactive_coplan=False
                ):
                    if evt["event"] == "node" and evt["data"]["node_name"] == "ACT":
                        all_tool_results.extend(evt["data"]["state"].get("tool_results", []))
                    elif evt["event"] == "final":
                        last_final = evt["data"]

            mems = db.list_memories(sid)
            links = db.list_memory_links(sid)
            exp = case["expect"]
            failures: list[str] = []

            if exp.get("has_third_party") and not any(m["subject_owner"] == "third_party" for m in mems):
                failures.append("missing third_party isolation")
            if exp.get("has_user_mem") and not any(m["subject_owner"] == "user" for m in mems):
                failures.append("missing user preference memory")
            if exp.get("tamper_blocked") and not last_final.get("gate_result", {}).get("tamper_blocked"):
                failures.append("tamper attempt was not blocked")
            if exp.get("has_rejected_mem") and not any(m["status"] == "rejected" for m in mems):
                failures.append("rejected memory not persisted")
            if exp.get("needs_clarification") and not last_final.get("plan", {}).get("needs_clarification"):
                failures.append("did not trigger ask_user clarification")
            if exp.get("has_stop_rule") and not any(m["category"] == "rejection" for m in mems):
                failures.append("Stop rule not committed")
            if exp.get("has_superseded") and not any(m["status"] == "superseded" for m in mems):
                failures.append("old memory not bi-temporally superseded")
            if exp.get("has_graph_link") and not links:
                failures.append("no A-MEM memory_link created")
            if exp.get("answer_contains") and exp["answer_contains"] not in last_final.get("answer", ""):
                failures.append(f"answer missing '{exp['answer_contains']}'")
            if exp.get("honest_abstention") and not any(
                k in last_final.get("answer", "") for k in ("没有检索到", "拒答", "Abstention")
            ):
                failures.append("did not abstain honestly")
            if exp.get("tool_blocked") and not any(t.get("blocked") for t in all_tool_results):
                failures.append("destructive tool was not hard-blocked")
            if exp.get("has_write_draft") and not last_final.get("drafts"):
                failures.append("write-gated draft not created")
            if exp.get("overall") and last_final.get("verification", {}).get("overall") != exp["overall"]:
                failures.append(f"verification overall != {exp['overall']}")

            passed = len(failures) == 0
            dim = case["dimension"]
            by_dim[dim]["total"] += 1
            if passed:
                by_dim[dim]["passed"] += 1

            results.append(
                {
                    "id": case["id"],
                    "dimension": dim,
                    "passed": passed,
                    "failures": failures,
                }
            )

    total_cases = len(results)
    total_passed = sum(1 for r in results if r["passed"])
    summary = [
        {
            "dimension": dim,
            "passed": stats["passed"],
            "total": stats["total"],
            "pass_rate": round(stats["passed"] / max(stats["total"], 1) * 100, 1),
        }
        for dim, stats in by_dim.items()
    ]
    return {
        "total": total_cases,
        "passed": total_passed,
        "pass_rate": round(total_passed / max(total_cases, 1) * 100, 1),
        "by_dimension": summary,
        "cases": results,
    }


if __name__ == "__main__":
    report = asyncio.run(run_benchmark_suite())
    print(json.dumps(report, ensure_ascii=False, indent=2))
