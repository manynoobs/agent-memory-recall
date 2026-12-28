"""Markdown frontmatter parsing and token-efficient text helpers."""

from __future__ import annotations

import re

FRONTMATTER_RE = re.compile(r"\A---\r?\n(.*?)\r?\n---\r?\n?", re.S)


def parse_frontmatter(text: str) -> tuple[dict[str, str], str]:
    """Extract simple ``key: value`` YAML-style frontmatter and return ``(meta, body)``."""
    match = FRONTMATTER_RE.match(text)
    if not match:
        return {}, text
    meta = dict(re.findall(r"^([A-Za-z0-9_-]+):\s*(.*)$", match.group(1), re.M))
    return meta, text[match.end() :]


def clip(text: str, limit: int) -> str:
    """Trim whitespace and clip text to ``limit`` characters."""
    s = text.strip()
    return s if len(s) <= limit else s[:limit].rstrip() + "..."


def mentions(term: str, text: str) -> bool:
    """Match whole words for ASCII keywords (avoiding e.g. 'ui' inside 'build') and substring otherwise."""
    pat = re.escape(term)
    if term.isascii():
        return bool(re.search(rf"(?<![a-z]){pat}s?(?![a-z])", text, re.I))
    return bool(re.search(pat, text, re.I))


def clean_ask(prompt: str) -> str:
    """Extract the user's actual request by stripping fenced code blocks and status headers."""
    stripped = re.sub(r"```.*?```", " ", prompt, flags=re.S)
    stripped = re.split(r"\n\s*L[0-3]\s*[|:]", stripped, maxsplit=1)[0]
    return stripped.strip()[:280]


def decisions_first(body: str) -> str:
    """Move volatile Status/Details sections to the bottom so clipping preserves Decisions."""
    parts = re.split(r"^(?=- \S)", body.strip() + "\n", flags=re.M)
    head, sections = parts[0], parts[1:]
    late_prefixes = ("- Status", "- Current Status", "- Details")
    late = [sec for sec in sections if sec.startswith(late_prefixes)]
    early = [sec for sec in sections if sec not in late]
    return head + "".join(early + late)


def compact_rules(body: str) -> str:
    """Compress ``## P-xx Title`` preference blocks into single-line summaries."""
    out: list[str] = []
    for part in re.split(r"^(?=## P-\d+ )", body, flags=re.M):
        header = re.match(r"## P-\d+ (.*?)\s*(?:\[[\w-]+\])?\s*\n", part)
        if not header:
            continue
        ex_m = re.search(r"^- Example[^:]*:\s*(.*)$", part, re.M)
        av_m = re.search(r"^- Avoid[^:]*:\s*(.*)$", part, re.M)
        if ex_m and av_m:
            out.append(f"- {header.group(1)} (e.g.: {clip(ex_m.group(1), 55)} | avoid: {clip(av_m.group(1), 55)})")
        else:
            out.append(f"- {header.group(1)}")
    return "\n".join(out) if out else clip(body, 600)
