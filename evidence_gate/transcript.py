"""Read a Claude Code transcript (JSONL) and split it into turns."""
from __future__ import annotations

import json
from dataclasses import dataclass, field

from .core import ToolCall


@dataclass
class Turn:
    prompt: str
    tools: list[ToolCall] = field(default_factory=list)
    final_text: str = ""


def _detail(name: str, inp: dict) -> str:
    for key in ("command", "file_path", "path", "pattern", "prompt", "description"):
        if isinstance(inp.get(key), str):
            return inp[key]
    return ""


def _is_real_prompt(entry: dict) -> bool:
    if entry.get("type") != "user" or entry.get("isSidechain") or entry.get("isMeta"):
        return False
    content = entry.get("message", {}).get("content")
    if isinstance(content, str):
        # skip command wrappers such as <command-name> and the feedback a Stop hook injects
        return not content.startswith("<") and not content.startswith("Stop hook feedback:")
    if isinstance(content, list):
        return not any(isinstance(i, dict) and i.get("type") == "tool_result" for i in content)
    return False


def _prompt_text(entry: dict) -> str:
    content = entry["message"]["content"]
    if isinstance(content, str):
        return content
    return " ".join(i.get("text", "") for i in content if isinstance(i, dict))


def read_entries(path: str) -> list[dict]:
    entries = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                entries.append(json.loads(line))
            except json.JSONDecodeError:
                continue  # a partially written last line must not break the hook
    return entries


def split_turns(entries: list[dict]) -> list[Turn]:
    turns: list[Turn] = []
    current: Turn | None = None
    pending_text: list[str] = []
    for e in entries:
        if _is_real_prompt(e):
            if current is not None:
                current.final_text = "\n".join(pending_text)
                turns.append(current)
            current = Turn(prompt=_prompt_text(e))
            pending_text = []
            continue
        if current is None or e.get("type") != "assistant" or e.get("isSidechain"):
            continue
        for item in e.get("message", {}).get("content") or []:
            if not isinstance(item, dict):
                continue
            if item.get("type") == "tool_use":
                current.tools.append(ToolCall(item.get("name", ""), _detail(item.get("name", ""), item.get("input") or {})))
                pending_text = []  # only text after the last tool call is the final message
            elif item.get("type") == "text":
                pending_text.append(item.get("text", ""))
    if current is not None:
        current.final_text = "\n".join(pending_text)
        turns.append(current)
    return turns


def last_turn(path: str) -> Turn | None:
    turns = split_turns(read_entries(path))
    return turns[-1] if turns else None
