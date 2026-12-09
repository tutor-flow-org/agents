"""Вход и завершение сессии: минимальный контекст и уборка своих ресурсов."""

import argparse
import json
import shutil
from contextlib import nullcontext
from pathlib import Path

from workspace import ROOT, Workspace, fail, identifier


def session_dir(root, ws, session):
    parent = (ws.path if ws else root / "workspaces") / ".sessions"
    if parent.is_symlink() or (root / "workspaces").is_symlink():
        fail("некорректный каталог сессий")
    path = parent / session
    if path.is_symlink():
        fail("каталог сессии не должен быть символьной ссылкой")
    return path


def start(root, ws, session):
    path = session_dir(root, ws, session)
    record = {"session": session, "workspace": ws.name if ws else None}
    marker = path / ".session.json"
    if path.exists():
        if not marker.is_file() or marker.is_symlink() or json.loads(marker.read_text()) != record:
            fail("каталог принадлежит другой сессии")
    else:
        path.mkdir(parents=True)
        marker.write_text(json.dumps(record) + "\n")
    base = ws.path if ws else root
    print(f"Точка входа: {base / 'agents/AGENTS.md'}")
    print("Читай AGENTS.md и скиллы только затронутых репозиториев; BR/UC — по задаче.")
    if ws:
        print(f"Workspace {ws.name}: {ws.path}")
        print("Checkout-ы: " + ", ".join(
            f"{name}={info['branch'] or info['base'][:8]}" for name, info in ws.data["repos"].items()
        ))
    else:
        print(f"Общая папка: {root}; отдельная рабочая копия задачи ещё не выбрана.")
    print(f"Только временные файлы, логи и кэши сессии: {path}")


def end(root, ws, session, complete, purge_dev, remote, quick=False):
    path = session_dir(root, ws, session)
    marker = path / ".session.json"
    expected = {"session": session, "workspace": ws.name if ws else None}
    if not marker.is_file() or marker.is_symlink() or json.loads(marker.read_text()) != expected:
        fail("не подтверждена принадлежность временного каталога; workspace не затронут")
    # Маркер оставляем до конца: при прерывании уборку можно повторить.
    for entry in path.iterdir():
        if entry == marker:
            continue
        if entry.is_dir() and not entry.is_symlink():
            shutil.rmtree(entry)
        else:
            entry.unlink()
    marker.unlink()
    path.rmdir()
    print(f"Временный каталог сессии {session} удалён")
    if not ws:
        print("Общие репозитории и чужие процессы не затронуты.")
        return
    if ws.active_sessions():
        print("Есть другие активные сессии; DEV и рабочие копии сохранены.")
        return
    if quick:
        print(f"Workspace {ws.name} сохранён. DEV и ветки проверяются отдельно при завершении задачи.")
        return
    ws.down()
    if complete:
        ws.remove(purge_dev, remote)
    else:
        print(f"Workspace {ws.name} сохранён для продолжения задачи; DEV остановлен, если был подготовлен.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("action", choices=("start", "end"))
    parser.add_argument("--id", required=True, type=identifier, help="Стабильный ID сессии")
    parser.add_argument("--workspace", type=identifier, help="ID задачи, если workspace уже создан")
    parser.add_argument("--complete", action="store_true", help="Задача завершена, проверить возможность удаления")
    parser.add_argument("--purge-dev", action="store_true", help="Разрешено удалить одноразовые тома DEV")
    parser.add_argument("--remote", action="store_true", help="Разрешено удалить проверенные удалённые ветки")
    args = parser.parse_args()
    if args.complete and (args.action != "end" or not args.workspace):
        parser.error("--complete требует end и --workspace")
    if (args.purge_dev or args.remote) and not args.complete:
        parser.error("--purge-dev и --remote требуют --complete")
    try:
        root = args.root.resolve()
        ws = Workspace(root, args.workspace) if args.workspace else None
        with ws.lock() if ws else nullcontext():
            if ws:
                ws.load()
            if args.action == "start":
                start(root, ws, args.id)
            else:
                end(root, ws, args.id, args.complete, args.purge_dev, args.remote)
        return 0
    except (RuntimeError, OSError, ValueError, KeyError) as error:
        print(f"Session: {error}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
