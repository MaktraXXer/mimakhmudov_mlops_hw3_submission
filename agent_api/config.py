import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RAG = json.loads((ROOT / "config/rag.json").read_text(encoding="utf-8"))
OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434").rstrip("/")
KNOWLEDGE_PATH = ROOT / "data/knowledge.jsonl"
