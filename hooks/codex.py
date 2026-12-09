"""Адаптер JSON-событий Codex; общая логика находится в scripts/session.py."""

import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from session import end, start
from workspace import ROOT, Workspace
from setup import REPOS


def context(cwd):
    """Не выполнять хуки для других проектов, даже при глобальной регистрации."""
    relative = cwd.resolve().relative_to(ROOT)
    parts = relative.parts
    if not parts or parts[0] in REPOS:
        return None
    if len(parts) >= 2 and parts[0] == "workspaces":
        if len(parts) == 2 or parts[2] in REPOS:
            ws = Workspace(ROOT, parts[1])
            if ws.path.is_symlink():
                raise ValueError("символьная ссылка вместо workspace")
            return ws.load()
    raise ValueError("вне TutorFlow")


def main():
    event = json.load(sys.stdin)
    if event.get("hook_event_name") not in {"SessionStart", "SessionEnd"}:
        return
    try:
        ws = context(Path(event["cwd"]))
    except (ValueError, KeyError, OSError):
        return
    raw_id = event.get("session_id")
    if not isinstance(raw_id, str) or not raw_id:
        return
    session = "codex-" + hashlib.sha256(raw_id.encode()).hexdigest()[:24]
    if event["hook_event_name"] == "SessionStart":
        if ws:
            with ws.lock():
                start(ROOT, ws.load(), session)
        else:
            start(ROOT, None, session)
        return
    # SessionEnd ограничен тремя секундами. Не запускать здесь Docker,
    # сетевые операции или удаление worktree. Ищем регистрацию по ID,
    # включая случай перехода из общего checkout-а в workspace.
    candidates = [None]
    directory = ROOT / "workspaces"
    if directory.is_symlink():
        raise ValueError("символьная ссылка вместо каталога workspaces")
    if directory.is_dir():
        for marker in directory.glob(f"*/.sessions/{session}/.session.json"):
            candidate = Workspace(ROOT, marker.parents[2].name)
            candidates.append(candidate)
    for candidate in candidates:
        base = candidate.path if candidate else directory
        if not (base / ".sessions" / session / ".session.json").is_file():
            continue
        if candidate:
            with candidate.lock():
                end(ROOT, candidate.load(), session, False, False, False, quick=True)
        else:
            end(ROOT, None, session, False, False, False, quick=True)


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, ValueError, OSError, KeyError) as error:
        print(f"TutorFlow hook: {error}", file=sys.stderr)
        sys.exit(1)
