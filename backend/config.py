"""Configuration for GlassMe Personal Agent."""
from __future__ import annotations

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
KNOWLEDGE_DIR = BASE_DIR / "knowledge"
FRONTEND_DIR = BASE_DIR / "frontend"
DOCS_DIR = BASE_DIR / "docs"
DATA_DIR = Path(os.getenv("GLASSME_DATA_DIR", str(BASE_DIR / "data")))
DB_PATH = Path(os.getenv("GLASSME_DB_PATH", str(DATA_DIR / "glassme.db")))

# Optional OpenAI-compatible LLM settings (leave empty for zero-key deterministic local engine)
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "").strip()
OPENAI_BASE_URL = os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/")
OPENAI_MODEL = os.getenv("OPENAI_MODEL", "gpt-4o-mini").strip()
OPENAI_FAST_MODEL = os.getenv("OPENAI_FAST_MODEL", OPENAI_MODEL).strip()

# Rate limiting & safety caps for public deployment
RATE_LIMIT_PER_MINUTE = int(os.getenv("GLASSME_RATE_LIMIT_PER_MIN", "30"))
MAX_TURNS_PER_SESSION = int(os.getenv("GLASSME_MAX_TURNS_PER_SESSION", "20"))
