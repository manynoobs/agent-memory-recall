"""File-first local memory, context assembly, and fuzzy recall for AI coding agents."""

from .context import build_context, detect_project_root, reset_session_state
from .frontmatter import clean_ask, compact_rules, decisions_first, mentions, parse_frontmatter
from .search import RecallResult, parse_query, recall

__all__ = [
    "RecallResult",
    "build_context",
    "clean_ask",
    "compact_rules",
    "decisions_first",
    "detect_project_root",
    "mentions",
    "parse_frontmatter",
    "parse_query",
    "recall",
    "reset_session_state",
]
