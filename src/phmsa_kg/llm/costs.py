"""A Markdown report of what the model calls cost, from the usage log and the traces."""

from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path
from typing import Any

from phmsa_kg.llm import spend


def _lines(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()] if path.exists() else []


def _calls(path: Path) -> list[dict[str, Any]]:
    """The logged calls: reservations and releases are bookkeeping, not spend."""
    return [entry for entry in spend.read_log(path) if "kind" not in entry]


def _table(title: str, heads: list[str], rows: list[list[str]]) -> list[str]:
    if not rows:
        return []
    return [f"## {title}", "", "| " + " | ".join(heads) + " |", "|" + "---|" * len(heads),
            *("| " + " | ".join(row) + " |" for row in rows), ""]


def cost_report(usage_log: Path, traces_dir: Path) -> str:
    entries = _calls(usage_log)
    total = sum(entry["cost"] for entry in entries)
    out = ["# LLM costs", "", f"Spent in all: ${total:.2f} over {len(entries)} calls.", ""]
    for title, head, key in (("By purpose", "Purpose", lambda e: e.get("purpose", "unknown")),
                             ("By day", "Day", lambda e: str(e.get("at", "unknown"))[:10]),
                             ("By model", "Model", lambda e: e.get("model", "unknown"))):
        sums: dict[str, float] = defaultdict(float)
        for entry in entries:
            sums[key(entry)] += entry["cost"]
        out += _table(title, [head, "Cost"], [[name, f"${cost:.2f}"] for name, cost in sorted(sums.items())])
    tokens = {name: sum(entry.get(name, 0) for entry in entries) for name in
              ("input_tokens", "output_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")}
    if entries:
        out += _table("Tokens", ["Input", "Output", "Cache writes", "Cache reads"],
                      [[f"{count:,}" for count in tokens.values()]])
    runs: list[list[str]] = []
    for path in sorted(traces_dir.glob("*.jsonl")) if traces_dir.exists() else []:
        steps = _lines(path)
        model_calls = sum(1 for step in steps if step.get("kind") == "model")
        tool_calls = sum(1 for step in steps if step.get("kind") == "tool")
        latency = sum(step.get("latency_ms", 0) for step in steps) / 1000
        runs.append([path.stem, str(model_calls), str(tool_calls), f"{latency:.1f} s"])
    out += _table("Runs", ["Run", "Model calls", "Tool calls", "Latency"], runs)
    return "\n".join(out).rstrip() + "\n"
