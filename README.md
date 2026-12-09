# TutorFlow — агенты

Общие скиллы и рабочие окружения. Открой общую папку с соседними репозиториями и начни с AGENTS.md; локальные инструкции и скиллы находятся в соответствующих репозиториях.

## Подготовка
- `python3 scripts/setup.py --check` — проверить checkout-ы и хуки.
- `python3 scripts/setup.py` — клонировать отсутствующие репозитории и установить pre-commit; существующие checkout-ы не обновляются и не переключаются.
- `python3 scripts/check.py` — проверка скиллов и ссылок.
- `python3 -m unittest discover -s tests` — тесты общей автоматизации.
- Для Codex: задай абсолютный путь к основному agents в TUTORFLOW_AGENTS, объедини hooks/codex.json с пользовательскими hooks и доверь через /hooks. SessionEnd только освобождает регистрацию и удаляет временные файлы. CoS автоматически не подключён.

## Окружение задачи
Из основного agents:
- `python3 scripts/workspace.py create task-42 backend frontend` — изолированные worktree с ветками task/task-42; agents и docs фиксированы. База по умолчанию локальная main, `--base` выбирает другую ревизию.
- `python3 scripts/workspace.py up task-42` — подготовить и запустить изолированный локальный DEV; `--config-only` проверяет конфигурацию без запуска.
- `python3 scripts/workspace.py list` / `down task-42` — список / остановка с сохранением данных.
- `python3 scripts/workspace.py remove task-42` — убрать завершённые worktree; незакоммиченные, незамерженные и неизвестные файлы сохраняются. Удаление томов требует `--purge-dev`, проверенных удалённых веток — `--remote`.
- Сквозные проверки — из ops задачи: `scripts/check.sh`.

Не переиспользуй production-ключи и данные. Подготовка и тесты выполняются локально. Подробности перехода — [migration.md](migration.md).
