"""Проверка общих агентских инструкций без внешних зависимостей."""

import argparse
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NAME = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
LINK = re.compile(r"\[[^\]]+\]\(([^)\s]+)\)")


def check(root: Path) -> list[str]:
    errors = []
    skills = root / ".agents" / "skills"
    if not skills.is_dir():
        return [f"{skills}: нет каталога скиллов"]
    for folder in sorted(skills.iterdir()):
        if not folder.is_dir():
            continue
        path = folder / "SKILL.md"
        if not NAME.fullmatch(folder.name) or len(folder.name) > 64:
            errors.append(f"{folder}: неверное имя скилла")
        if not path.is_file():
            errors.append(f"{path}: отсутствует")
            continue
        raw = path.read_text()
        parts = raw.split("---", 2)
        if len(parts) != 3 or parts[0].strip() or not parts[2].strip():
            errors.append(f"{path}: нужны YAML frontmatter и инструкция")
            continue
        meta = parts[1]
        name = re.search(r"^name:\s*(\S+)\s*$", meta, re.M)
        description = re.search(r"^description:[ \t]*(\S.*)$", meta, re.M)
        if not name or name.group(1).strip("'\042") != folder.name:
            errors.append(f"{path}: name должен совпадать с именем каталога")
        if not description:
            errors.append(f"{path}: требуется description")
    files = sorted(root.glob("*.md")) + sorted(skills.rglob("*.md"))
    for path in files:
        for target in LINK.findall(path.read_text()):
            if target.startswith(("https://", "http://", "mailto:", "#")):
                continue
            if not (path.parent / target.split("#", 1)[0]).exists():
                errors.append(f"{path}: битая ссылка {target}")
    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT, help="Корень проверяемого репозитория.")
    args = parser.parse_args()
    errors = check(args.root.resolve())
    for error in errors:
        print(error)
    count = len(list((args.root / ".agents/skills").glob("*/SKILL.md")))
    print(f"Скиллы: {count}; ошибок: {len(errors)}")
    return int(bool(errors))


if __name__ == "__main__":
    raise SystemExit(main())
