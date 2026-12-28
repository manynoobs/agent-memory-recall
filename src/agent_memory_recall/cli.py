"""CLI entrypoint for agent-memory-recall."""

from __future__ import annotations

import argparse
import json
import os
import time
from pathlib import Path
from typing import Sequence

from .context import build_context, reset_session_state, state_file_for
from .frontmatter import parse_frontmatter
from .search import recall


def default_memory_dir() -> Path:
    env = os.environ.get("AGENT_MEMORY_DIR")
    return Path(env).expanduser() if env else Path.home() / ".local/share/agent-memory"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="agent-recall",
        description="File-first local memory recall and project-scoped context assembly for AI coding agents.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_search = sub.add_parser("search", help="Search Markdown memories and agent transcripts.")
    p_search.add_argument("words", nargs="+", help="Keywords (use | inside an argument for OR alternatives).")
    p_search.add_argument("--days", type=float, default=90.0, help="Transcript lookback window in days.")
    p_search.add_argument("--limit", type=int, default=12, help="Maximum hits per section.")
    p_search.add_argument("--memory-dir", type=Path, default=default_memory_dir(), help="Root memory directory.")
    p_search.add_argument("--claude-dir", type=Path, default=Path.home() / ".claude/projects", help="Claude transcripts directory.")
    p_search.add_argument("--codex-dir", type=Path, default=Path.home() / ".codex/sessions", help="Codex transcripts directory.")
    p_search.add_argument("--json", action="store_true", help="Output JSON.")

    p_ctx = sub.add_parser("context", help="Assemble project-scoped context for a prompt.")
    p_ctx.add_argument("--cwd", required=True, help="Working directory for project detection.")
    p_ctx.add_argument("--prompt", required=True, help="User prompt text.")
    p_ctx.add_argument("--agent", default="cli", help="Agent identifier.")
    p_ctx.add_argument("--session-id", default=None, help="Session ID (defaults to fresh timestamp).")
    p_ctx.add_argument("--memory-dir", type=Path, default=default_memory_dir(), help="Root memory directory.")
    p_ctx.add_argument("--state-dir", type=Path, default=None, help="Per-session state directory.")
    p_ctx.add_argument("--reset", action="store_true", help="Reset session state before assembling context.")

    p_idx = sub.add_parser("index", help="List indexed projects, rules, preferences, and cards.")
    p_idx.add_argument("--memory-dir", type=Path, default=default_memory_dir(), help="Root memory directory.")
    p_idx.add_argument("--json", action="store_true", help="Output JSON.")

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    if args.command == "search":
        res = recall(
            args.words,
            memory_dir=args.memory_dir,
            claude_dir=args.claude_dir,
            codex_dir=args.codex_dir,
            days=args.days,
            limit=args.limit,
        )
        if args.json:
            print(json.dumps(res.to_dict(), ensure_ascii=False, indent=2))
            return 0
        print("## Memory Files")
        print("\n".join(res.memory_hits) if res.memory_hits else "(none)")
        print(f"\n## User Prompts ({len(res.user_hits)})")
        for hit in res.user_hits:
            print(f"- {hit.timestamp} [{hit.source}] {hit.location}\n  {hit.snippet}\n  file: {hit.path}")
        print(f"\n## Assistant Replies ({len(res.assistant_hits)})")
        for hit in res.assistant_hits:
            print(f"- {hit.timestamp} [{hit.source}] {hit.location}\n  {hit.snippet}\n  file: {hit.path}")
        return 0

    if args.command == "context":
        sid = args.session_id or str(int(time.time()))
        sdir = args.state_dir or (args.memory_dir / ".state")
        if args.reset:
            reset_session_state(state_file_for(sdir, args.agent, sid))
        out = build_context(
            agent=args.agent,
            session_id=sid,
            cwd=args.cwd,
            prompt=args.prompt,
            memory_dir=args.memory_dir,
            state_dir=sdir,
        )
        print(out)
        return 0

    if args.command == "index":
        summary: dict[str, list[dict[str, str]]] = {}
        for bucket in ("projects", "rules", "preferences", "cards"):
            entries: list[dict[str, str]] = []
            bdir = args.memory_dir / bucket
            if bdir.exists():
                for md in sorted(bdir.glob("*.md")):
                    meta, _ = parse_frontmatter(md.read_text(encoding="utf-8"))
                    entries.append({"name": md.stem, **meta})
            summary[bucket] = entries
        if args.json:
            print(json.dumps(summary, ensure_ascii=False, indent=2))
        else:
            for bucket, entries in summary.items():
                print(f"{bucket}: {len(entries)}")
                for item in entries:
                    print(f"  - {item['name']} ({item.get('title', '')})")
        return 0

    return 1
