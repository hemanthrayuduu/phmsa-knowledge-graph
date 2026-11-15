"""One JSONL trace per run: counts, hashes and timings, never the text of a prompt, an argument or a result."""

from __future__ import annotations

import hashlib
import json
import secrets
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from phmsa_kg import config


def new_run_id() -> str:
    """Like 20261120T140311Z-a1b2."""
    return f"{datetime.now(UTC):%Y%m%dT%H%M%SZ}-{secrets.token_hex(2)}"


def args_hash(args: Any) -> str:
    return hashlib.sha256(json.dumps(args, sort_keys=True, default=str).encode()).hexdigest()[:16]


class Trace:
    def __init__(self, run_id: str, purpose: str, build_id: str = "unknown", traces_dir: Path | None = None):
        self.run_id = run_id
        self.purpose = purpose
        self.build_id = build_id
        self.traces_dir = traces_dir
        self.steps = 0

    @property
    def path(self) -> Path:
        return (self.traces_dir or config.cache_dir() / "traces") / f"{self.run_id}.jsonl"

    def _write(self, line: dict[str, Any]) -> None:
        self.steps += 1
        line = {"run_id": self.run_id, "step": self.steps, "purpose": self.purpose, "build_id": self.build_id,
                "at": datetime.now(UTC).isoformat(timespec="seconds"), **line}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a") as out:
            out.write(json.dumps(line) + "\n")

    def model_step(self, *, role: str, model: str, effort: str | None, usage: Any, latency: float,
                   prompt_version: str) -> None:
        self._write({"kind": "model", "role": role, "model": model, "effort": effort,
                     "input_tokens": getattr(usage, "input_tokens", None) or 0,
                     "output_tokens": getattr(usage, "output_tokens", None) or 0,
                     "cache_read_tokens": getattr(usage, "cache_read_input_tokens", None) or 0,
                     "latency_ms": round(latency * 1000), "prompt_version": prompt_version})

    def tool_step(self, *, role: str, name: str, args: Any, result: str, latency: float,
                  prompt_version: str) -> None:
        self._write({"kind": "tool", "role": role, "tool": name, "args_hash": args_hash(args),
                     "result_bytes": len(result.encode()), "latency_ms": round(latency * 1000),
                     "prompt_version": prompt_version})
