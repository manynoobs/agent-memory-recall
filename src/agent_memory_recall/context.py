"""Project-scoped stateful context assembly for agent prompt hooks."""

from __future__ import annotations

import json
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from .frontmatter import clean_ask, clip, compact_rules, decisions_first, mentions, parse_frontmatter

NOISE_RE = re.compile(
    r"^\s*(<|# AGENTS\.md|\[SYSTEM|Caveat:|This session is being continued|"
    r"The following is a <SYSTEM_MESSAGE>|Stop hook|Another Claude session)"
)
TAKEOVER_RE = re.compile(r"hand ?-?off|take ?over|pick up where|resume previous", re.I)


def _broad_dirs() -> set[Path]:
    home = Path.home()
    return {home, home / "Documents", home / "Downloads", home / "Desktop", Path("/"), Path("/Users")}


def detect_project_root(cwd: str | Path) -> Path | None:
    """Walk upward from ``cwd`` to locate the nearest repository/spec root."""
    p = Path(cwd).expanduser().resolve()
    broad = _broad_dirs()
    if "scratch-workspaces" in str(p) or p in broad:
        return None
    for loc in [p, *p.parents]:
        if loc in broad:
            break
        if (
            (loc / ".git").exists()
            or (loc / "spec.md").is_file()
            or (loc / "progress.md").is_file()
            or (loc / "pyproject.toml").is_file()
        ):
            return loc
    return p


def match_project_files(root: Path, projects_dir: Path) -> list[Path]:
    """Return project memory files whose ``paths`` frontmatter matches ``root`` most specifically."""
    if not projects_dir.exists():
        return []
    found: list[tuple[int, Path]] = []
    for md in projects_dir.glob("*.md"):
        meta, _ = parse_frontmatter(md.read_text(encoding="utf-8"))
        for raw in meta.get("paths", "").split("|"):
            raw = raw.strip()
            if not raw:
                continue
            path = Path(raw).expanduser().resolve()
            if root == path or path in root.parents or root in path.parents:
                found.append((len(path.parts), md))
    top_depth = max((depth for depth, _ in found), default=0)
    return sorted({md for depth, md in found if depth == top_depth})[:2]


def progress_head(root: Path, max_age_days: int = 7) -> str:
    """Read the first section of ``progress.md`` if recently updated."""
    f = root / "progress.md"
    if not f.is_file() or time.time() - f.stat().st_mtime > max_age_days * 86400:
        return ""
    lines: list[str] = []
    sections = 0
    for line in f.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.startswith("## "):
            sections += 1
            if sections > 1:
                break
        lines.append(line)
    when = datetime.fromtimestamp(f.stat().st_mtime).strftime("%Y-%m-%d")
    return f"(updated {when})\n" + clip("\n".join(lines), 500)


def match_preferences(
    prompt: str,
    rules_dir: Path,
    prefs_dir: Path,
    seen: set[str],
    always_include: list[str] | tuple[str, ...] = (),
) -> tuple[list[str], list[str]]:
    """Select full rule docs and up to 2 most relevant preference files by keyword hits."""
    q = clean_ask(prompt)
    fixed_out: list[str] = []
    scored: list[tuple[bool, int, str, Path, dict[str, str], str]] = []
    hit_keys: list[str] = []

    candidates: list[tuple[bool, Path]] = []
    if rules_dir.exists():
        candidates.extend((True, p) for p in sorted(rules_dir.glob("*.md")))
    if prefs_dir.exists():
        candidates.extend((False, p) for p in sorted(prefs_dir.glob("*.md")))

    for is_rule, path in candidates:
        meta, body = parse_frontmatter(path.read_text(encoding="utf-8"))
        key = f"rules/{path.stem}" if is_rule else path.stem
        if key in seen:
            continue
        terms = [t.strip() for t in meta.get("keywords", "").split("|") if t.strip()]
        hits = sum(mentions(t, q) for t in terms)
        if key not in always_include and hits == 0:
            continue
        if is_rule:
            hit_keys.append(key)
            title = meta.get("title", path.stem)
            fixed_out.append(f"[{title}]\n{body.strip()}")
        else:
            scored.append((key in always_include, hits, key, path, meta, body))

    scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
    pref_out: list[str] = []
    for is_forced, _, key, path, meta, body in scored:
        if not is_forced and len(pref_out) >= 2:
            break
        hit_keys.append(key)
        title = meta.get("title", path.stem)
        pref_out.append(f"[{title} Preferences] ({path})\n{compact_rules(body.strip())}")

    return fixed_out + pref_out, hit_keys


def all_preference_titles(prefs_dir: Path, skip: set[str]) -> str:
    """Summarize all preference titles on turn 1 in compact one-line-per-category form."""
    if not prefs_dir.exists():
        return ""
    lines: list[str] = []
    for path in sorted(prefs_dir.glob("*.md")):
        if path.stem in skip:
            continue
        meta, body = parse_frontmatter(path.read_text(encoding="utf-8"))
        titles = re.findall(r"^## P-\d+ (.*?)(?:\s*\[[\w-]+\])?\s*$", body, re.M)
        if titles:
            lines.append(f"[{meta.get('title', path.stem)}] " + "; ".join(titles))
    if not lines:
        return ""
    return "[Preference Index]\n" + "\n".join(lines)


def match_cards(
    prompt: str,
    cards_dir: Path,
    seen: set[str],
    min_hits: int = 2,
) -> tuple[list[str], list[tuple[str, str]]]:
    """Attach up to 2 validated (trial/adopted) instruction cards matching >= ``min_hits`` keywords."""
    if not prompt or not cards_dir.exists():
        return [], []
    q = clean_ask(prompt)
    ranked: list[tuple[bool, int, Path, dict[str, str], str]] = []
    for path in cards_dir.glob("*.md"):
        meta, body = parse_frontmatter(path.read_text(encoding="utf-8"))
        if path.stem in seen or meta.get("status") not in ("trial", "adopted"):
            continue
        terms = [t.strip() for t in meta.get("keywords", "").split("|") if len(t.strip()) >= 2]
        hits = sum(mentions(t, q) for t in terms)
        if hits >= min_hits:
            how_m = re.search(r"## (?:Method|Approach|Steps)\n(.*?)(\n## |\Z)", body, re.S)
            how = clip(how_m.group(1) if how_m else body, 200)
            ranked.append((meta.get("status") == "adopted", hits, path, meta, how))

    ranked.sort(key=lambda r: (r[0], r[1]), reverse=True)
    out: list[str] = []
    used: list[tuple[str, str]] = []
    for adopted, _, path, meta, how in ranked[:2]:
        cid = meta.get("id", path.stem)
        title = meta.get("title", path.stem)
        badge = "adopted" if adopted else "trial"
        out.append(f"- {cid} {title} ({badge}): {how} [{path}]")
        used.append((path.stem, cid))
    return out, used


def find_handoff(root: Path, handoffs_dir: Path, is_first: bool, prompt: str) -> list[str]:
    """Return handoff summary or pointer if a recent (<48h) handoff exists for the project."""
    f = handoffs_dir / f"{root.name}.md"
    if not f.exists() or time.time() - f.stat().st_mtime > 48 * 3600:
        return []
    when = datetime.fromtimestamp(f.stat().st_mtime).strftime("%m-%d %H:%M")
    if TAKEOVER_RE.search(prompt):
        return [f"[Handoff from {when}] ({f})\n{clip(f.read_text(encoding='utf-8'), 6000)}"]
    return [f"[Recent Handoff ({when})] {f}"] if is_first else []


def state_file_for(state_dir: Path, agent: str, session_id: str) -> Path:
    safe_sid = re.sub(r"[^A-Za-z0-9_-]", "", session_id)[:80]
    return state_dir / f"{agent}-{safe_sid}.json"


def reset_session_state(state_file: Path, compacted: int = 0) -> None:
    """Re-arm first-turn context injection while remembering previously loaded preferences."""
    if not state_file.exists():
        return
    st = json.loads(state_file.read_text(encoding="utf-8"))
    again = sorted(set(st.get("prefs", [])) | set(st.get("again", [])))
    state_file.write_text(
        json.dumps(
            {
                "first": True,
                "seen": {},
                "prefs": [],
                "cards": st.get("cards", []),
                "again": again,
                "compacted": compacted,
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )


def build_context(
    *,
    agent: str,
    session_id: str,
    cwd: str,
    prompt: str,
    memory_dir: Path,
    state_dir: Path | None = None,
    rules_dir: Path | None = None,
    handoffs_dir: Path | None = None,
    record_usage: bool = True,
) -> str:
    """Assemble project-scoped memory context for a prompt turn."""
    if not prompt.strip() or NOISE_RE.match(prompt):
        return ""

    resolved_state_dir = state_dir or (memory_dir / ".state")
    resolved_state_dir.mkdir(parents=True, exist_ok=True)
    sf = state_file_for(resolved_state_dir, agent, session_id)
    st: dict[str, Any] = (
        json.loads(sf.read_text(encoding="utf-8"))
        if sf.exists()
        else {"first": True, "seen": {}, "prefs": [], "cards": []}
    )

    root = detect_project_root(cwd) if cwd else None
    parts: list[str] = []
    first = bool(st.get("first", True))

    if first and root is not None:
        parts.append(f"Project: {root}")
        for pf in match_project_files(root, memory_dir / "projects"):
            meta, body = parse_frontmatter(pf.read_text(encoding="utf-8"))
            label = f": {meta['title']}" if meta.get("title") else ""
            parts.append(f"[Project Memory{label}] ({pf})\n{clip(decisions_first(body), 1800)}")
        ph = progress_head(root)
        if ph:
            parts.append(f"[progress.md]\n{clip(ph, 500)}")

    ask = prompt[:600]
    if root is not None:
        parts.extend(find_handoff(root, handoffs_dir or (memory_dir / "handoffs"), first, ask))

    prefs, hit_prefs = match_preferences(
        ask,
        rules_dir or (memory_dir / "rules"),
        memory_dir / "preferences",
        set(st.get("prefs", [])),
        st.pop("again", []),
    )
    if first:
        titles = all_preference_titles(memory_dir / "preferences", set(hit_prefs))
        if titles:
            parts.append(titles)
    parts.extend(prefs)

    cards_out, used_cards = match_cards(
        clean_ask(ask),
        memory_dir / "cards",
        set(st.get("cards", [])),
    )
    if cards_out:
        parts.append("[Applicable Cards]\n" + "\n".join(cards_out))
        if record_usage and agent != "preview":
            usage_log = memory_dir / "usage.jsonl"
            usage_log.parent.mkdir(parents=True, exist_ok=True)
            with usage_log.open("a", encoding="utf-8") as fh:
                for _, cid in used_cards:
                    fh.write(
                        json.dumps(
                            {
                                "at": datetime.now().isoformat(timespec="seconds"),
                                "agent": agent,
                                "session": session_id,
                                "cwd": cwd,
                                "card": cid,
                                "ask": ask[:200],
                            },
                            ensure_ascii=False,
                        )
                        + "\n"
                    )

    st["first"] = False
    st["prefs"] = list(st.get("prefs", [])) + hit_prefs
    st["cards"] = list(st.get("cards", [])) + [stem for stem, _ in used_cards]
    sf.write_text(json.dumps(st, ensure_ascii=False), encoding="utf-8")

    if not parts:
        return ""
    return "[Local Memory Context]\n" + "\n\n".join(parts).rstrip()
