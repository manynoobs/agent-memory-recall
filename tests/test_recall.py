"""Unit tests for agent_memory_recall."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from agent_memory_recall import cli
from agent_memory_recall.context import build_context, detect_project_root, reset_session_state, state_file_for
from agent_memory_recall.frontmatter import clean_ask, compact_rules, decisions_first, mentions, parse_frontmatter
from agent_memory_recall.search import recall


def test_mentions_enforces_word_boundaries_for_ascii():
    assert mentions("ui", "Fix the UI layout") is True
    assert mentions("ui", "Build the guide quickly") is False
    assert mentions("hook", "Added multiple hooks") is True


def test_decisions_first_moves_status_and_details_to_end():
    body = "# Project\n- Current Status: wip\n- Decisions: use sqlite\n- Details: extra notes\n"
    reordered = decisions_first(body)
    assert reordered.index("- Decisions:") < reordered.index("- Current Status:")
    assert reordered.index("- Decisions:") < reordered.index("- Details:")


def test_compact_rules_condenses_preference_blocks():
    body = (
        "## P-01 Keep diffs minimal [style]\n"
        "- Example: edit only the target function\n"
        "- Avoid: reformatting unrelated modules\n"
    )
    compacted = compact_rules(body)
    assert "Keep diffs minimal" in compacted
    assert "edit only the target function" in compacted
    assert "reformatting unrelated modules" in compacted


def test_build_context_assembles_project_prefs_cards_and_delta_turns(tmp_path):
    mem = tmp_path / "memory"
    proj_repo = tmp_path / "workspace" / "billing-api"
    (proj_repo / ".git").mkdir(parents=True)
    (proj_repo / "progress.md").write_text("## Current\nMigrating webhooks.\n", encoding="utf-8")

    (mem / "projects").mkdir(parents=True)
    (mem / "projects" / "billing.md").write_text(
        f"---\ntitle: Billing API\npaths: {proj_repo}\n---\n- Decisions: Use idempotency keys.\n",
        encoding="utf-8",
    )
    (mem / "preferences").mkdir(parents=True)
    (mem / "preferences" / "backend.md").write_text(
        "---\ntitle: Backend\nkeywords: webhook|idempotency|retry\n---\n"
        "## P-01 Validate signatures [security]\n- Example: verify HMAC first\n- Avoid: trusting raw body\n",
        encoding="utf-8",
    )
    (mem / "cards").mkdir(parents=True)
    (mem / "cards" / "L-01.md").write_text(
        "---\nid: L-01\ntitle: Safe Webhook Retries\nstatus: adopted\nkeywords: webhook|retry|queue\n---\n"
        "## Method\nUse exponential backoff with dead-letter queues.\n",
        encoding="utf-8",
    )
    # Candidate card must not be injected before evaluation.
    (mem / "cards" / "L-02.md").write_text(
        "---\nid: L-02\ntitle: Untested Card\nstatus: candidate\nkeywords: webhook|retry\n---\n## Method\nDraft.\n",
        encoding="utf-8",
    )

    state_dir = tmp_path / "state"
    ctx1 = build_context(
        agent="claude",
        session_id="s1",
        cwd=str(proj_repo),
        prompt="Implement webhook retry queue handling",
        memory_dir=mem,
        state_dir=state_dir,
    )
    assert "Billing API" in ctx1
    assert "Use idempotency keys" in ctx1
    assert "Migrating webhooks" in ctx1
    assert "Backend Preferences" in ctx1
    assert "L-01 Safe Webhook Retries" in ctx1
    assert "L-02 Untested Card" not in ctx1

    # Second turn with same topic emits nothing redundant.
    ctx2 = build_context(
        agent="claude",
        session_id="s1",
        cwd=str(proj_repo),
        prompt="Keep working on webhook retry",
        memory_dir=mem,
        state_dir=state_dir,
    )
    assert ctx2 == ""

    # Compaction reset re-injects project memory and previously used preferences.
    reset_session_state(state_file_for(state_dir, "claude", "s1"), compacted=1)
    ctx3 = build_context(
        agent="claude",
        session_id="s1",
        cwd=str(proj_repo),
        prompt="Proceed with option A",
        memory_dir=mem,
        state_dir=state_dir,
    )
    assert "Billing API" in ctx3
    assert "Backend Preferences" in ctx3


def test_recall_searches_memory_and_transcripts_with_or_groups(tmp_path):
    mem = tmp_path / "memory"
    (mem / "projects").mkdir(parents=True)
    (mem / "projects" / "audio.md").write_text("Low-latency TTS streaming pipeline notes.\n", encoding="utf-8")

    claude_dir = tmp_path / "claude" / "proj"
    claude_dir.mkdir(parents=True)
    now_iso = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    (claude_dir / "chat1.jsonl").write_text(
        "\n".join([
            json.dumps({
                "type": "user",
                "timestamp": now_iso,
                "cwd": "/work/audio-app",
                "message": {"content": "Compare voice latency across streaming providers"},
            }),
            json.dumps({
                "type": "user",
                "timestamp": now_iso,
                "cwd": "/work/audio-app",
                "isCompactSummary": True,
                "message": {"content": "Compare voice latency across streaming providers"},
            }),
            json.dumps({
                "type": "assistant",
                "timestamp": now_iso,
                "cwd": "/work/audio-app",
                "message": {"content": [{"type": "text", "text": "Measured 180ms latency for voice streaming."}]},
            }),
        ]) + "\n",
        encoding="utf-8",
    )

    res = recall(["voice|tts", "latency"], memory_dir=mem, claude_dir=tmp_path / "claude")
    assert len(res.memory_hits) == 1
    assert len(res.user_hits) == 1
    assert len(res.assistant_hits) == 1
    assert "180ms latency" in res.assistant_hits[0].snippet


def test_cli_index_and_search_json(tmp_path, capsys):
    mem = tmp_path / "memory"
    (mem / "rules").mkdir(parents=True)
    (mem / "rules" / "core.md").write_text("---\ntitle: Core Rules\nkeywords: deploy\n---\nCheck logs.\n", encoding="utf-8")

    rc = cli.main(["index", "--memory-dir", str(mem), "--json"])
    assert rc == 0
    indexed = json.loads(capsys.readouterr().out)
    assert indexed["rules"][0]["title"] == "Core Rules"

    rc2 = cli.main([
        "search", "deploy|logs",
        "--memory-dir", str(mem),
        "--claude-dir", str(tmp_path / "none1"),
        "--codex-dir", str(tmp_path / "none2"),
        "--json",
    ])
    assert rc2 == 0
    searched = json.loads(capsys.readouterr().out)
    assert len(searched["memory_hits"]) == 2
    assert any("Check logs." in h for h in searched["memory_hits"])


def test_detect_project_root_and_clean_ask(tmp_path):
    repo = tmp_path / "my-repo"
    sub = repo / "src" / "pkg"
    sub.mkdir(parents=True)
    (repo / "pyproject.toml").write_text("[project]\nname='x'\n", encoding="utf-8")
    assert detect_project_root(sub) == repo

    raw = "Refactor cache\n```python\ndef foo(): pass\n```\nL1 | app: goal"
    assert clean_ask(raw) == "Refactor cache"
    meta, body = parse_frontmatter("---\ntitle: X\n---\nHello")
    assert meta == {"title": "X"}
    assert body == "Hello"
