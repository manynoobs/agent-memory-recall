# agent-memory-recall

[![CI](https://github.com/raymond/agent-memory-recall/actions/workflows/ci.yml/badge.svg)](https://github.com/raymond/agent-memory-recall/actions/workflows/ci.yml)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

File-first local memory, project-scoped context assembly, and fuzzy keyword recall for AI coding agents without vector databases or background daemons.

## Problem

Dumping an entire memory directory into every agent prompt wastes tokens and introduces irrelevant constraints. Meanwhile, embedding-based vector stores add operational complexity and obscure why a rule was injected.

`agent-memory-recall` uses plain Markdown files with YAML-style frontmatter:

- **Project-scoped context assembly**: Detects the active repository root, selects the most specific project memory file, prioritizes `Decisions` before `Status` when clipping, and tracks per-session state so subsequent turns only receive new deltas.
- **Whole-word keyword matching**: Matches ASCII terms on word boundaries (avoiding false positives like `ui` matching `build`) and attaches at most two relevant preference files or validated instruction cards per turn.
- **Cross-session recall**: Searches Markdown memories and local JSONL agent transcripts using AND/OR keyword groups (`"voice|tts" "latency"`), stripping injected system tags and deduplicating human utterances.

## Architecture

```mermaid
flowchart LR
    A[User Prompt + CWD] --> B[Detect Project Root]
    B --> C[Match Project Memory + progress.md]
    A --> D[Whole-Word Keyword Match]
    D --> E[Rules + Top 2 Preferences + Validated Cards]
    C --> F[Per-Session State Check]
    E --> F
    F -- Turn 1 / Compaction Reset --> G[Emit Full Scoped Context]
    F -- Subsequent Turn --> H[Emit Delta Only]
```

## Installation

```bash
pip install -e .
```

## Quick Start

Search across Markdown memories and historical agent transcripts:

```bash
agent-recall search "voice|tts" "latency" --days 90 --limit 10
```

Assemble context for a specific working directory and prompt:

```bash
agent-recall context --cwd ./my-project --prompt "Add webhook retry queue"
```

Reset session injection state after context compaction:

```bash
agent-recall context --cwd ./my-project --session-id s1 --reset --prompt "Continue with option A"
```

Inspect all indexed memory artifacts:

```bash
agent-recall index --json
```

## Testing

```bash
PYTHONPATH=src pytest -v
```
