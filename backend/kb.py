"""Local-first Markdown Workspace & BM25/CJK hybrid retriever with live file editing and dynamic boundary parsing."""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from backend.config import KNOWLEDGE_DIR


def tokenize(text: str) -> list[str]:
    """Tokenize mixed Chinese + English text using ASCII words + CJK unigrams & bigrams."""
    text_lower = text.lower()
    tokens: list[str] = re.findall(r"[a-z0-9_+#.-]+", text_lower)
    cjk_runs = re.findall(r"[\u4e00-\u9fff]+", text_lower)
    for run in cjk_runs:
        if len(run) == 1:
            tokens.append(run)
        else:
            for i in range(len(run) - 1):
                tokens.append(run[i : i + 2])
    return tokens


@dataclass
class KBChunk:
    chunk_id: str
    source_file: str
    heading: str
    content: str
    tokens: list[str]


class PersonalKB:
    """Inspectable Markdown-based workspace with BM25 hybrid retrieval, live reload, and dynamic boundary extraction."""

    def __init__(self, knowledge_dir: Path | None = None) -> None:
        self.knowledge_dir = knowledge_dir or KNOWLEDGE_DIR
        self.chunks: list[KBChunk] = []
        self.doc_freq: dict[str, int] = {}
        self.avg_len: float = 1.0
        self.reload()

    def reload(self) -> None:
        self.chunks = []
        if not self.knowledge_dir.exists():
            return
        for md_file in sorted(self.knowledge_dir.glob("*.md")):
            raw = md_file.read_text(encoding="utf-8")
            sections = re.split(r"(?m)^(?=##\s+)", raw)
            for idx, sec in enumerate(sections):
                sec = sec.strip()
                if not sec:
                    continue
                first_line = sec.splitlines()[0].lstrip("#").strip()
                chunk_id = f"{md_file.name}#s{idx}"
                toks = tokenize(sec)
                self.chunks.append(
                    KBChunk(
                        chunk_id=chunk_id,
                        source_file=md_file.name,
                        heading=first_line,
                        content=sec,
                        tokens=toks,
                    )
                )

        self.doc_freq = {}
        for ch in self.chunks:
            for tok in set(ch.tokens):
                self.doc_freq[tok] = self.doc_freq.get(tok, 0) + 1
        self.avg_len = (
            sum(len(ch.tokens) for ch in self.chunks) / max(len(self.chunks), 1)
        )

    def list_files(self) -> list[dict[str, Any]]:
        if not self.knowledge_dir.exists():
            return []
        files = []
        for md_file in sorted(self.knowledge_dir.glob("*.md")):
            content = md_file.read_text(encoding="utf-8")
            files.append(
                {
                    "name": md_file.name,
                    "size_bytes": len(content.encode("utf-8")),
                    "content": content,
                }
            )
        return files

    def read_file(self, filename: str) -> str | None:
        safe_name = Path(filename).name
        target = self.knowledge_dir / safe_name
        if not target.exists() or target.suffix != ".md":
            return None
        return target.read_text(encoding="utf-8")

    def write_file(self, filename: str, content: str) -> dict[str, Any]:
        safe_name = Path(filename).name
        if not safe_name.endswith(".md"):
            raise ValueError("Only .md workspace files can be edited")
        self.knowledge_dir.mkdir(parents=True, exist_ok=True)
        target = self.knowledge_dir / safe_name
        target.write_text(content, encoding="utf-8")
        self.reload()
        return {"name": safe_name, "size_bytes": len(content.encode("utf-8")), "kb_chunks": len(self.chunks)}

    def append_note(self, entry: str) -> dict[str, Any]:
        notes_path = self.knowledge_dir / "NOTES.md"
        existing = notes_path.read_text(encoding="utf-8") if notes_path.exists() else "# NOTES.md\n\n"
        updated = existing.rstrip() + f"\n- {entry.strip()}\n"
        notes_path.write_text(updated, encoding="utf-8")
        self.reload()
        return {"file": "NOTES.md", "appended": entry.strip(), "kb_chunks": len(self.chunks)}

    def search(self, query: str, top_k: int = 4) -> list[dict[str, Any]]:
        if not self.chunks:
            return []
        q_tokens = tokenize(query)
        if not q_tokens:
            return []
        n_docs = len(self.chunks)
        k1, b = 1.5, 0.75
        scored: list[tuple[float, KBChunk]] = []
        for ch in self.chunks:
            tf_map: dict[str, int] = {}
            for t in ch.tokens:
                tf_map[t] = tf_map.get(t, 0) + 1
            score = 0.0
            dl = len(ch.tokens)
            for qt in set(q_tokens):
                tf = tf_map.get(qt, 0)
                if tf == 0:
                    continue
                df = self.doc_freq.get(qt, 0)
                idf = math.log(1.0 + (n_docs - df + 0.5) / (df + 0.5))
                denom = tf + k1 * (1.0 - b + b * dl / max(self.avg_len, 1.0))
                score += idf * (tf * (k1 + 1.0)) / max(denom, 1e-6)
            if score > 0:
                scored.append((score, ch))
        scored.sort(key=lambda x: x[0], reverse=True)
        return [
            {
                "chunk_id": ch.chunk_id,
                "source_file": ch.source_file,
                "heading": ch.heading,
                "score": round(score, 3),
                "content": ch.content,
            }
            for score, ch in scored[:top_k]
        ]

    def get_non_goal_terms(self) -> list[str]:
        """Dynamically parse explicit out-of-scope / non-goal items from USER.md or profile.md."""
        terms: list[str] = []
        for ch in self.chunks:
            if any(k in ch.heading.lower() for k in ("non-goal", "boundary", "boundaries", "边界")):
                for line in ch.content.splitlines():
                    s = line.strip()
                    if s.startswith("- ") and "not led" not in s.lower() and "核心强项" not in s:
                        terms.append(s[2:].strip())
        return terms
