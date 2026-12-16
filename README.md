# Начать разработку TutorFlow

Нужны Git с доступом к репозиториям организации, Python и uv, Node.js 24 с npm. Для полного DEV и сквозных проверок нужен локальный Docker с Compose v2. Версия Python для backend указана в [.python-version](https://github.com/tutor-flow-org/backend/blob/main/.python-version).

## Клонировать

```sh
mkdir tutorflow && cd tutorflow
git clone https://github.com/tutor-flow-org/agents.git
cd agents
uv tool install pre-commit
python3 scripts/setup.py
```

`setup.py` клонирует недостающие репозитории рядом с `agents` и устанавливает Git-хуки. `python3 scripts/setup.py --check` показывает состояние подготовки. Правила работы — в [AGENTS.md](AGENTS.md).

## Запустить

Выполните из `agents`. Замените `task-42` именем своей задачи.

```sh
python3 scripts/workspace.py create task-42 backend frontend --dev
npm --prefix ../workspaces/task-42/frontend ci
```

**Только интерфейс.** [dev:preview](https://github.com/tutor-flow-org/frontend/blob/main/README.md#локальный-запуск-и-проверки) использует тестовые данные без Docker, API и базы. Откройте адрес из вывода Vite.

```sh
npm --prefix ../workspaces/task-42/frontend run dev:preview
```

**Полное окружение.** Команда запускает приложение, PostgreSQL и Mailpit. Адреса интерфейса, API и Mailpit появятся в выводе.

```sh
python3 scripts/workspace.py up task-42
```

Остановка с сохранением данных — `python3 scripts/workspace.py down task-42`.

## Проверить

Из `agents` перейдите в `ops` окружения задачи. [Полная проверка в ops](https://github.com/tutor-flow-org/ops/blob/main/README.md#проверки) включает сборки frontend и сквозные тесты на отдельной PostgreSQL.

```sh
cd ../workspaces/task-42/ops
npm --prefix tests/e2e ci
npm --prefix tests/e2e exec -- playwright install chromium
sh scripts/check.sh
```
