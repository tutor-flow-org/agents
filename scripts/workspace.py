"""Изолированные рабочие копии задачи и необязательный локальный DEV."""

import argparse
import json
import os
import re
import shutil
import socket
import secrets
import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

from setup import REPOS, ROOT, git, repo_problem

DEV_REPOS = ("ops", "backend", "frontend")
PORTS = ("POSTGRES", "BACKEND", "FRONTEND", "MAILPIT", "MAILPIT_UI", "E2E_API", "E2E_WEB")
CACHES = {".venv", "node_modules", "__pycache__", ".pytest_cache", ".ruff_cache",
          ".hypothesis", ".mypy_cache", "dist", ".coverage"}


def fail(message):
    raise RuntimeError(message)


def checked(repo, *args):
    result = git(repo, *args)
    if result.returncode:
        fail(f"{repo.name}: git {' '.join(args)}: {result.stderr.strip()}")
    return result.stdout.strip()


def identifier(value):
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,39}", value):
        raise argparse.ArgumentTypeError("ID: до 40 строчных латинских букв, цифр и дефисов")
    return value


def write_dev_file(path, content):
    if path.is_symlink():
        fail("Некорректный файл конфигурации DEV")
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        stream.write(content)
    try:
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


class Workspace:
    def __init__(self, root, name):
        self.root = root.resolve()
        self.path = self.root / "workspaces" / name
        self.file = self.path / ".workspace.json"
        self.name = name
        self.data = {}
        if self.path.parent.is_symlink() or self.path.is_symlink():
            fail("workspace не должен быть символьной ссылкой")

    def save(self):
        temporary = self.file.with_suffix(".tmp")
        temporary.write_text(json.dumps(self.data, indent=2) + "\n")
        temporary.replace(self.file)

    @contextmanager
    def lock(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        lock = self.path.parent / f".lock-{self.name}"
        try:
            lock.mkdir()
        except FileExistsError:
            fail(f"{self.name}: выполняется другая операция (или осталась блокировка)")
        try:
            yield
        finally:
            lock.rmdir()

    def load(self):
        if not self.file.is_file() or self.file.is_symlink():
            fail(f"{self.name}: нет управляемого workspace")
        self.data = json.loads(self.file.read_text())
        if self.data["name"] != self.name or not re.fullmatch(
            rf"tutorflow-{re.escape(self.name)}-[a-f0-9]{{8}}", self.data["project"]
        ):
            fail("неверный манифест workspace")
        return self

    def add(self, name, writable=False):
        source, target = self.root / name, self.path / name
        if problem := repo_problem(source):
            fail(f"{name}: {problem}")
        base = self.data["bases"][name]
        branch = f"task/{self.name}" if writable else None
        if target.exists() or target.is_symlink():
            fail(f"{target}: путь уже существует")
        if branch and git(source, "show-ref", "--verify", "--quiet",
                          f"refs/heads/{branch}").returncode == 0:
            fail(f"{name}: ветка {branch} уже существует")
        args = ["-b", branch] if branch else ["--detach"]
        checked(source, "worktree", "add", *args, str(target), base)
        self.data["repos"][name] = {"base": base, "branch": branch}
        self.save()

    def create(self, repos, base, dev):
        if self.path.exists():
            fail("workspace уже существует; используй его повторно")
        required = set(repos) | {"agents", "docs"}
        if dev:
            required.update(DEV_REPOS)
        bases = {}
        for name in sorted(set(required) | set(DEV_REPOS)):
            source = self.root / name
            problem = repo_problem(source)
            if problem:
                if name in required:
                    fail(f"{name}: {problem}")
                continue
            result = git(source, "rev-parse", "--verify", f"{base}^{{commit}}")
            if result.returncode:
                if name in required:
                    fail(f"{name}: нет ревизии {base}")
                continue
            bases[name] = result.stdout.strip()
            if name in repos and git(source, "show-ref", "--verify", "--quiet",
                                    f"refs/heads/task/{self.name}").returncode == 0:
                fail(f"{name}: ветка задачи уже существует")
        self.path.mkdir(parents=True, exist_ok=False)
        self.data = {"name": self.name, "project": f"tutorflow-{self.name}-{uuid4().hex[:8]}",
                     "bases": bases, "repos": {}}
        self.save()
        for name in sorted(required):
            self.add(name, name in repos)
        print(f"Workspace: {self.path}")
        print("Рабочие ветки: " + ", ".join(sorted(repos)) + "; остальные checkout-ы фиксированы.")
        print("Использованы локальные ревизии, без fetch и незакоммиченных изменений.")

    def active_sessions(self):
        directory = self.path / ".sessions"
        if directory.is_symlink():
            fail("некорректный каталог сессий")
        return list(directory.iterdir()) if directory.is_dir() else []

    def reserve_ports(self):
        # Сохраняем уникальность и для остановленных workspace. Внешний процесс
        # всё ещё может занять порт позднее; Compose в этом случае завершится ошибкой.
        lock = self.path.parent / ".ports-lock"
        try:
            lock.mkdir()
        except FileExistsError:
            fail("другая задача выделяет порты (или осталась блокировка)")
        sockets = []
        try:
            reserved = set()
            for path in self.path.parent.glob("*/.workspace.json"):
                reserved.update(json.loads(path.read_text()).get("ports", {}).values())
            ports = {}
            for key in PORTS:
                for _ in range(100):
                    sock = socket.socket()
                    try:
                        sock.bind(("127.0.0.1", 0))
                        port = sock.getsockname()[1]
                        if port not in reserved:
                            sockets.append(sock)
                            ports[key] = port
                            reserved.add(port)
                            break
                    finally:
                        if sock not in sockets:
                            sock.close()
                else:
                    fail("не удалось выделить свободный порт")
            self.data["ports"] = ports
            self.save()
        finally:
            for sock in sockets:
                sock.close()
            lock.rmdir()

    def prepare_dev(self):
        for name in DEV_REPOS:
            if name not in self.data["repos"]:
                if name not in self.data["bases"]:
                    fail(f"{name}: нет зафиксированной ревизии для DEV")
                self.add(name)
        if "ports" not in self.data:
            self.reserve_ports()
        project, ports = self.data["project"], self.data["ports"]
        config = self.path / ".dev.env"
        if config.is_symlink() or (config.exists() and not config.is_file()):
            fail("Некорректный файл конфигурации DEV")
        if not config.exists():
            volumes = self.docker("volume", "ls", "-q", "--filter",
                                  f"label=com.docker.compose.project={project}", capture=True)
            if volumes.strip():
                fail("У DEV есть тома, но нет ключей; восстанови .dev.env")
            env = {"POSTGRES_PASSWORD": secrets.token_hex(24),
                   "IDENTITY_SECRET": secrets.token_hex(32),
                   "TUTORFLOW_DEV_PROJECT": project}
            env.update({f"{key}_PORT": str(value) for key, value in ports.items()})
            env["IDENTITY_MAILPIT_PORT"] = str(ports["MAILPIT"])
            env["IDENTITY_MAILPIT_UI_PORT"] = str(ports["MAILPIT_UI"])
            write_dev_file(config, "".join(f"{key}={value}\n" for key, value in env.items()))

    def dev_environment(self):
        path = self.path / ".dev.env"
        if path.is_symlink() or not path.is_file() or path.stat().st_mode & 0o077:
            fail("Нужен собственный приватный .dev.env")
        env = dict(line.split("=", 1) for line in path.read_text().splitlines())
        if env.get("TUTORFLOW_DEV_PROJECT") != self.data["project"]:
            fail("Неверное имя DEV")
        for key in ("POSTGRES_PASSWORD", "IDENTITY_SECRET"):
            if not re.fullmatch(r"[a-f0-9]{48,64}", env.get(key, "")):
                fail("Неверные ключи DEV")
        for key, port in self.data["ports"].items():
            if env.get(f"{key}_PORT") != str(port):
                fail("Порты DEV не соответствуют манифесту")
        return env

    def docker(self, *args, capture=False):
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("COMPOSE_", "DOCKER_"))}
        config = self.path / ".dev.env"
        if config.is_file():
            for line in config.read_text().splitlines():
                env.pop(line.partition("=")[0], None)
        endpoint = subprocess.run(
            ["docker", "context", "inspect", "default", "--format", "{{.Endpoints.docker.Host}}"],
            env=env, text=True, capture_output=True,
        )
        if endpoint.returncode or not endpoint.stdout.strip().startswith(("unix://", "npipe://")):
            fail("DEV разрешён только на локальном Docker daemon")
        result = subprocess.run(["docker", "--context", "default", *args], env=env,
                                capture_output=capture, text=True)
        if result.returncode:
            fail(f"Docker: {args[0]} завершился ошибкой" +
                 (f": {result.stderr.strip()}" if capture else ""))
        return result.stdout if capture else ""

    def compose(self, *args, capture=False):
        # Явные DEV-файлы, имя проекта и переменные; не наследуем боевую конфигурацию.
        ops = self.path / "ops"
        return self.docker("compose", "--env-file", str(self.path / ".dev.env"),
                           "-p", self.data["project"], "--profile", "identity", "-f", str(ops / "deploy/compose.yaml"),
                           "-f", str(ops / "deploy/compose.dev.yaml"), *args, capture=capture)

    def validate_dev(self):
        env = self.dev_environment()
        config = json.loads(self.compose("config", "--format", "json", capture=True))
        project = self.data["project"]
        if config.get("name") != project:
            fail("Неверное имя Compose-проекта")
        database = f"postgresql+psycopg://tutorflow:{env['POSTGRES_PASSWORD']}@db:5432/tutorflow"
        services = config["services"]
        if set(services) != {"db", "mailpit", "migrate", "backend", "frontend"}:
            fail("Неизвестный сервис DEV")
        for service in ("backend", "migrate"):
            actual = services[service]["environment"]
            if actual.get("IDENTITY_DATABASE_URL") != database:
                fail(f"{service}: допустима только собственная тестовая БД")
        if services["db"]["environment"].get("POSTGRES_PASSWORD") != env["POSTGRES_PASSWORD"]:
            fail("Неверная конфигурация БД DEV")
        backend = services["backend"]["environment"]
        if (backend.get("IDENTITY_SECRET") != env["IDENTITY_SECRET"]
                or backend.get("IDENTITY_LOCAL_MAILPIT") != "1"
                or backend.get("IDENTITY_LOCAL_MAILPIT_HOST") != "mailpit"
                or backend.get("IDENTITY_SECURE_COOKIE") != "0"
                or set(backend) != {"IDENTITY_DATABASE_URL", "IDENTITY_SECRET",
                                    "IDENTITY_LOCAL_MAILPIT", "IDENTITY_LOCAL_MAILPIT_HOST",
                                    "IDENTITY_SECURE_COOKIE"}):
            fail("Неверная конфигурация тестового API")
        for service, cfg in services.items():
            if cfg.get("container_name") or cfg.get("privileged") or cfg.get("network_mode"):
                fail(f"{service}: нет изоляции контейнера")
            if "build" in cfg:
                build = cfg["build"]
                if not cfg.get("image", "").startswith(project + "-"):
                    fail(f"{service}: образ не принадлежит workspace")
                if not Path(build["context"]).resolve().is_relative_to(self.path):
                    fail(f"{service}: контекст сборки вне workspace")
                dockerfile = Path(build["context"]) / build.get("dockerfile", "Dockerfile")
                if not dockerfile.resolve().is_relative_to(self.path):
                    fail(f"{service}: Dockerfile вне workspace")
            if any(p.get("host_ip") != "127.0.0.1" for p in cfg.get("ports", [])):
                fail(f"{service}: порт не ограничен loopback")
            for mount in cfg.get("volumes", []):
                if mount.get("type") == "bind" and not Path(mount["source"]).resolve().is_relative_to(self.path):
                    fail(f"{service}: bind mount вне workspace")
        for kind in ("volumes", "networks"):
            for cfg in config.get(kind, {}).values():
                if cfg.get("external") or not cfg.get("name", "").startswith(project + "_"):
                    fail(f"Общий ресурс {kind} запрещён")
        return config

    def up(self, config_only=False):
        self.prepare_dev()
        self.validate_dev()
        if not config_only:
            self.compose("build", "backend", "frontend")
            self.compose("up", "-d", "--no-build", "--wait", "--wait-timeout", "120")
        p = self.data["ports"]
        print(f"Frontend: http://127.0.0.1:{p['FRONTEND']}")
        print(f"Backend: http://127.0.0.1:{p['BACKEND']}")
        print(f"Mailpit: http://127.0.0.1:{p['MAILPIT_UI']}")

    def down(self):
        if "ports" in self.data:
            self.validate_dev()
            self.compose("down", "--remove-orphans")

    def preflight_remove(self):
        if self.active_sessions():
            fail("Есть активные сессии; workspace сохранён")
        for name, info in self.data["repos"].items():
            if name not in REPOS:
                fail("неизвестный репозиторий в манифесте")
            if problem := repo_problem(self.root / name):
                fail(f"{name}: {problem}")
            repo = self.path / name
            registered = checked(self.root / name, "worktree", "list", "--porcelain", "-z")
            if repo.is_symlink() or f"worktree {repo}" not in registered.split("\0"):
                fail(f"{name}: рабочая копия не принадлежит workspace")
            state = checked(repo, "status", "--porcelain", "--untracked-files=normal",
                            "--ignored=matching", "-z")
            for item in state.split("\0"):
                if not item:
                    continue
                if item.startswith("!! ") and CACHES.intersection(Path(item[3:]).parts):
                    continue
                fail(f"{name}: есть изменения или сохраняемые файлы")
            head = checked(repo, "rev-parse", "HEAD")
            branch = git(repo, "symbolic-ref", "--short", "-q", "HEAD")
            if info["branch"]:
                if info["branch"] != f"task/{self.name}" or branch.stdout.strip() != info["branch"]:
                    fail(f"{name}: ветка задачи изменена")
                if git(repo, "merge-base", "--is-ancestor", head, "refs/heads/main").returncode:
                    fail(f"{name}: результат не подтверждён в локальной main; workspace сохранён")
            elif branch.returncode == 0 or head != info["base"]:
                fail(f"{name}: изменена фиксированная ревизия")
        allowed = set(self.data["repos"]) | {".workspace.json", ".dev.env", ".sessions"}
        if any(p.name not in allowed or p.is_symlink() for p in self.path.iterdir()):
            fail("Есть неизвестные файлы в workspace")

    def remote_cleanup(self, name, branch, head):
        """Только явное поручение; сохраняем ветку при любом сомнении."""
        source = self.root / name
        ref = f"refs/heads/{branch}"
        result = git(source, "ls-remote", "--heads", "origin", ref, "refs/heads/main")
        if result.returncode:
            print(f"{name}: удалённая ветка не проверена")
            return
        refs = {r: sha for sha, r in (line.split("\t", 1) for line in result.stdout.splitlines())}
        if ref not in refs:
            return
        main = refs.get("refs/heads/main")
        if refs[ref] != head or not main or git(source, "merge-base", "--is-ancestor", head, main).returncode:
            print(f"{name}: удалённая ветка сохранена (результат в remote main не подтверждён)")
            return
        if not shutil.which("gh"):
            print(f"{name}: gh недоступен; удалённая ветка сохранена")
            return
        for field in ("--head", "--base"):
            prs = subprocess.run(
                ["gh", "pr", "list", "--repo", f"tutor-flow-org/{name}", "--state", "open",
                 field, branch, "--limit", "1", "--json", "number"],
                capture_output=True, text=True,
            )
            if prs.returncode or json.loads(prs.stdout):
                print(f"{name}: открытые PR не исключены; удалённая ветка сохранена")
                return
        result = git(source, "push", f"--force-with-lease={ref}:{head}", "origin", f":{ref}")
        if result.returncode:
            print(f"{name}: удалённая ветка не удалена: {result.stderr.strip()}")
        else:
            print(f"{name}: удалённая ветка удалена")

    def remove(self, purge_dev=False, remote=False):
        self.preflight_remove()
        if "ports" in self.data:
            self.validate_dev()
            volumes = self.docker("volume", "ls", "-q", "--filter",
                                  f"label=com.docker.compose.project={self.data['project']}", capture=True)
            if volumes.strip() and not purge_dev:
                fail("Тома DEV сохранены; для их удаления нужно явное --purge-dev")
            self.compose("down", "--remove-orphans", *(["--volumes"] if purge_dev else []))
            for component in ("backend", "frontend"):
                image = f"{self.data['project']}-{component}:dev"
                if self.docker("image", "ls", "-q", image, capture=True).strip():
                    self.docker("image", "rm", image)
        for name, info in list(self.data["repos"].items()):
            head = checked(self.path / name, "rev-parse", "HEAD")
            if remote and info["branch"]:
                self.remote_cleanup(name, info["branch"], head)
            checked(self.root / name, "worktree", "remove", str(self.path / name))
            if info["branch"]:
                # Не принуждаем Git удалять ветку; --delete также проверяет её сохранность.
                result = git(self.root / name, "branch", "-d", info["branch"])
                if result.returncode:
                    print(f"{name}: локальная ветка оставлена: {result.stderr.strip()}")
                else:
                    print(f"{name}: локальная ветка удалена")
                    if not remote:
                        print(f"{name}: удалённая ветка не проверялась")
            del self.data["repos"][name]
            self.save()
        for name in (".dev.env", ".workspace.json"):
            (self.path / name).unlink(missing_ok=True)
        if (self.path / ".sessions").is_dir():
            (self.path / ".sessions").rmdir()
        self.path.rmdir()
        print(f"{self.name}: workspace удалён")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    commands = parser.add_subparsers(dest="command", required=True)
    create = commands.add_parser("create")
    create.add_argument("name", type=identifier)
    create.add_argument("repos", nargs="+", choices=REPOS)
    create.add_argument("--base", default="main")
    create.add_argument("--dev", action="store_true", help="Подготовить checkout-ы DEV без запуска")
    commands.add_parser("list")
    for action in ("up", "down", "remove"):
        command = commands.add_parser(action)
        command.add_argument("name", type=identifier)
        if action == "up":
            command.add_argument("--config-only", action="store_true", help="Проверить конфигурацию без запуска")
        if action == "remove":
            command.add_argument("--purge-dev", action="store_true", help="Удалить также одноразовые тома DEV")
            command.add_argument("--remote", action="store_true",
                                 help="Также удалить подтверждённые завершённые удалённые ветки")
    args = parser.parse_args()
    try:
        if args.command == "list":
            for path in sorted((args.root / "workspaces").glob("*/.workspace.json")):
                ws = Workspace(args.root, identifier(path.parent.name)).load()
                print(f"{ws.name}: {', '.join(ws.data['repos'])}; sessions={len(ws.active_sessions())}")
            return 0
        ws = Workspace(args.root, args.name)
        with ws.lock():
            if args.command == "create":
                ws.create(set(args.repos), args.base, args.dev)
            else:
                ws.load()
                if args.command == "up":
                    ws.up(args.config_only)
                elif args.command == "down":
                    if len(ws.active_sessions()) > 1:
                        fail("Есть другие активные сессии; DEV не остановлен")
                    ws.down()
                else:
                    ws.remove(args.purge_dev, args.remote)
        return 0
    except (RuntimeError, OSError, ValueError, KeyError) as error:
        print(f"Workspace: {error}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
