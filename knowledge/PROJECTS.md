# PROJECTS.md — Technical Projects & Architecture Records

## Project 1: GlassMe — Local-First Glass-Box Personal Agent Runtime
- **ID**: `proj-glassme`
- **Architecture**: Hand-crafted 5-node state machine (`PLAN -> ACT -> VERIFY -> COMMIT_GATE`) backed by SQLite immutable snapshot trees, A-MEM Zettelkasten memory links, and 2-phase interactive Co-Planning.
- **Key Engineering Trade-offs**:
  - Replaced opaque orchestration wrappers with an explicit state machine (~500 LOC) to guarantee deterministic Time-Travel Forking and inspectable transitions.
  - Combined two-lane memory recall (BM25 + 30-day recency decay + importance + 1-hop graph expansion) with an independent `MemoryCommitGate` to block persistent sycophancy.
  - Enforced backend permission tiers (`read_only`, `write_gated`, `blocked`) with automatic retry, timeout, and structured tool audit logs.

## Project 2: Complex Instruction-Following & Agent Reliability Eval Suite
- **ID**: `proj-eval-suite`
- **Architecture**: Hybrid deterministic verifier + optional LLM-as-a-Judge evaluation harness covering multi-constraint instruction following, abstention boundaries, and cross-turn memory consistency.
- **Key Engineering Outcomes**:
  - Automated ~70% of rubric checks via deterministic code verifiers, reducing regression variance and evaluation latency.
  - Built 25+ adversarial regression scenarios aligned to PersonaMem-v2, PASB, KnowU-Bench, LongMemEval, and OpenAgentSafety.

## Project 3: Lightweight Hybrid Memory & Knowledge Router
- **ID**: `proj-hybrid-memory`
- **Architecture**: Zero-external-DB Markdown knowledge chunker with CJK bigram + English BM25 indexing, bi-temporal validity intervals `(valid_from, valid_to)`, and graph-linked memory consolidation.
- **Key Engineering Outcomes**:
  - Eliminated stale-fact pollution during knowledge updates by superseding old records with `valid_to` timestamps rather than blind appending.
  - Preserved low-latency local recall without requiring external vector databases or cloud lock-in.
