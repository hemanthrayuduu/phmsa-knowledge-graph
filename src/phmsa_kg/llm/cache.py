"""Results keyed by what produced them: a rerun costs nothing unless the model, the prompt version, the schema or
the input changes."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any

from phmsa_kg import config


def to_plain(value: Any) -> Any:
    """A response (an SDK model or a stand-in) as plain JSON data."""
    if isinstance(value, dict):
        return {key: to_plain(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [to_plain(item) for item in value]
    if hasattr(value, "model_dump"):
        return value.model_dump()
    if hasattr(value, "__dict__"):
        return {key: to_plain(item) for key, item in vars(value).items()}
    return value


class ResultCache:
    def __init__(self, name: str):
        self.name = name

    @property
    def root(self) -> Path:
        return config.cache_dir() / "llm" / self.name

    @staticmethod
    def key(model: str, prompt_version: str, schema: Any, text: str) -> str:
        parts = [model, prompt_version, json.dumps(schema, sort_keys=True, default=str), text]
        return hashlib.sha256(json.dumps(parts).encode()).hexdigest()

    def key_for(self, params: dict[str, Any], prompt_version: str) -> str:
        """The key of a request's parameters: its model, the schema in `output_config`, and its system and messages."""
        config_ = params.get("output_config") or {}
        schema = config_.get("format")
        text = json.dumps({"system": params.get("system"), "messages": params.get("messages"),
                           "tools": params.get("tools"), "max_tokens": params.get("max_tokens"),
                           "effort": config_.get("effort")}, sort_keys=True, default=str)
        return self.key(params["model"], prompt_version, schema, text)

    def path(self, key: str) -> Path:
        return self.root / key[:2] / f"{key}.json"

    def get(self, key: str) -> dict[str, Any] | None:
        path = self.path(key)
        return json.loads(path.read_text()) if path.exists() else None

    def put(self, key: str, result: dict[str, Any]) -> None:
        path = self.path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(f"{path.name}.{os.getpid()}.tmp")
        temporary.write_text(json.dumps(result))
        os.replace(temporary, path)
