"""Zero-vector-DB keyword search across Markdown memory and agent session logs."""

from __future__ import annotations

import json
import re
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

NOISE_RE = re.compile(
    r"^\s*(<|# AGENTS\.md|\[SYSTEM|Caveat:|This session is being continued|"
    r"Another Claude session|Base directory for this skill|\(Reload of)"
)
WRAPPER_TAG_RE = re.compile(r"<(system-reminder|ADDITIONAL_METADATA)\b[^>]*>.*?</\1[^>]*>|</?USER_REQUEST>", re.S)


@dataclass
class RecallHit:
    timestamp: str
    source: str
    location: str
    snippet: str
    path: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class RecallResult:
    memory_hits: list[str]
    user_hits: list[RecallHit]
    assistant_hits: list[RecallHit]

    def to_dict(self) -> dict[str, Any]:
        return {
            "memory_hits": self.memory_hits,
            "user_hits": [h.to_dict() for h in self.user_hits],
            "assistant_hits": [h.to_dict() for h in self.assistant_hits],
        }


def parse_query(words: list[str]) -> list[list[str]]:
    """Parse positional query terms where ``|`` separates OR alternatives."""
    groups = [[alt.lower() for alt in word.split("|") if alt] for word in words]
    return [g for g in groups if g]


def matches_query(text: str, groups: list[list[str]]) -> bool:
    """Return True when every OR-group has at least one substring match."""
    lower = text.lower()
    return all(any(term in lower for term in group) for group in groups)


def make_snippet(text: str, primary_group: list[str], width: int = 260) -> str:
    """Extract a readable single-line excerpt centered around the first keyword hit."""
    flat = re.sub(r"\s+", " ", text).strip()
    lower = flat.lower()
    positions = [pos for term in primary_group if (pos := lower.find(term)) >= 0]
    start = max(0, min(positions, default=0) - width // 3)
    prefix = "..." if start > 0 else ""
    suffix = "..." if start + width < len(flat) else ""
    return prefix + flat[start : start + width] + suffix


def _text_of(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return " ".join(
            block.get("text", "")
            for block in content
            if isinstance(block, dict) and block.get("type") in ("text", "input_text", "output_text")
        )
    return ""


def _own_words(text: str) -> str:
    cleaned = WRAPPER_TAG_RE.sub("", text).strip()
    if NOISE_RE.match(cleaned) or len(cleaned) > 3000:
        return ""
    return cleaned


def search_memory_files(memory_dir: Path, groups: list[list[str]], limit: int = 12) -> list[str]:
    """Search all Markdown files in ``memory_dir`` line by line."""
    if not memory_dir.exists() or not groups:
        return []
    hits: list[str] = []
    for md in sorted(memory_dir.rglob("*.md")):
        try:
            lines = md.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for idx, line in enumerate(lines, 1):
            if matches_query(line, groups):
                hits.append(f"{md}:{idx}: {line.strip()[:220]}")
                if len(hits) >= limit:
                    return hits
    return hits


def _scan_claude_dir(claude_dir: Path, groups: list[list[str]], since: float) -> list[tuple[str, str, str, str, str, str]]:
    rows: list[tuple[str, str, str, str, str, str]] = []
    if not claude_dir.exists():
        return rows
    for path in claude_dir.glob("*/*.jsonl"):
        if path.stat().st_mtime < since:
            continue
        for raw_line in path.open(encoding="utf-8", errors="replace"):
            if not matches_query(raw_line, groups):
                continue
            try:
                rec = json.loads(raw_line)
            except json.JSONDecodeError:
                continue
            cwd = rec.get("cwd", "")
            ts = rec.get("timestamp", "")
            q = rec.get("attachment") or {}
            if q.get("type") == "queued_command" and (q.get("origin") or {}).get("kind") == "human":
                txt = _text_of(q.get("prompt", ""))
                if txt and matches_query(txt, groups):
                    rows.append((ts, "Claude", "user", cwd, txt, str(path)))
                continue
            if rec.get("type") not in ("user", "assistant") or rec.get("isSidechain") or rec.get("isCompactSummary"):
                continue
            txt = _text_of((rec.get("message") or {}).get("content", ""))
            if txt and matches_query(txt, groups):
                rows.append((ts, "Claude", rec["type"], cwd, txt, str(path)))
    return rows


def _scan_codex_dir(codex_dir: Path, groups: list[list[str]], since: float) -> list[tuple[str, str, str, str, str, str]]:
    rows: list[tuple[str, str, str, str, str, str]] = []
    if not codex_dir.exists():
        return rows
    for path in codex_dir.rglob("*.jsonl"):
        if path.stat().st_mtime < since:
            continue
        cwd = ""
        for raw_line in path.open(encoding="utf-8", errors="replace"):
            if '"session_meta"' not in raw_line and not ('"message"' in raw_line and matches_query(raw_line, groups)):
                continue
            try:
                rec = json.loads(raw_line)
            except json.JSONDecodeError:
                continue
            payload = rec.get("payload") or {}
            if rec.get("type") == "session_meta":
                cwd = payload.get("cwd", cwd)
            elif rec.get("type") == "response_item" and payload.get("type") == "message":
                txt = _text_of(payload.get("content", ""))
                if txt and matches_query(txt, groups) and not txt.lstrip().startswith(("<", "# AGENTS.md")):
                    rows.append((rec.get("timestamp", ""), "Codex", payload.get("role", ""), cwd, txt, str(path)))
    return rows


def recall(
    words: list[str],
    *,
    memory_dir: Path,
    claude_dir: Path | None = None,
    codex_dir: Path | None = None,
    days: float = 90.0,
    limit: int = 12,
    now: float | None = None,
) -> RecallResult:
    """Search Markdown memories and local agent transcripts using fuzzy keyword groups."""
    groups = parse_query(words)
    if not groups:
        return RecallResult([], [], [])

    current_time = time.time() if now is None else now
    since = current_time - days * 86400
    memory_hits = search_memory_files(memory_dir, groups, limit=limit)

    raw_rows: list[tuple[str, str, str, str, str, str]] = []
    if claude_dir is not None:
        raw_rows.extend(_scan_claude_dir(claude_dir, groups, since))
    if codex_dir is not None:
        raw_rows.extend(_scan_codex_dir(codex_dir, groups, since))

    # Exclude ephemeral temp-dir automated runs.
    filtered = [r for r in raw_rows if not re.match(r"(/private)?(/var/folders|/tmp)/", r[3])]
    filtered.sort(key=lambda r: r[0], reverse=True)

    user_hits: list[RecallHit] = []
    seen_user: set[str] = set()
    assistant_by_file: dict[str, RecallHit] = {}

    for ts, agent, role, cwd, txt, path in filtered:
        if role == "user":
            cleaned = _own_words(txt)
            if cleaned and matches_query(cleaned, groups) and cleaned[:200] not in seen_user:
                seen_user.add(cleaned[:200])
                user_hits.append(
                    RecallHit(
                        timestamp=ts[:16].replace("T", " "),
                        source=agent,
                        location=cwd,
                        snippet=make_snippet(cleaned, groups[0]),
                        path=path,
                    )
                )
        elif role == "assistant" and path not in assistant_by_file:
            assistant_by_file[path] = RecallHit(
                timestamp=ts[:16].replace("T", " "),
                source=agent,
                location=cwd,
                snippet=make_snippet(txt, groups[0]),
                path=path,
            )

    return RecallResult(
        memory_hits=memory_hits[:limit],
        user_hits=user_hits[:limit],
        assistant_hits=list(assistant_by_file.values())[: max(1, limit // 2)],
    )
