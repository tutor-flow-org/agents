"""Проверка межрепозиторных задач, требований и PR доверенным кодом."""

import argparse
import base64
import json
import re
import subprocess
import sys
from collections.abc import Iterator
from contextlib import contextmanager, nullcontext
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from urllib.parse import urlparse


ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT.parent / "docs"
sys.path.insert(0, str(DOCS / "scripts"))
from specification import CASE_DOCUMENTS, RULE_DOCUMENTS, RULE_PATTERN, find_requirement

ORG = "tutor-flow-org"
REPOSITORIES = {f"{ORG}/{name}" for name in ("backend", "frontend", "docs", "agents", "ops", ".github", "tutorflow")}
DEPENDABOT_USER_ID = 49699333
GITHUB_REQUIREMENT_FILE_LIMIT = 512
GITHUB_REQUIREMENT_FILE_BYTE_LIMIT = 128 * 1024
GITHUB_REQUIREMENT_BYTE_LIMIT = 2 * 1024 * 1024
CONVENTIONAL = re.compile(r"^(feat|fix|refactor|perf|docs|test|style|build|ci|chore|revert)(\([a-z0-9][a-z0-9_-]*\))?!?: \S")
ISSUE_REF = re.compile(r"(?:\bIssue\s+|\b(?:Closes|Fixes|Resolves)\s+)(?:([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+))?#([1-9]\d*)", re.I)
ISSUE_URL = re.compile(r"https://github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)/issues/([1-9]\d*)")
REQ_ID = re.compile(r"^\[((?:UC|BR)-\d{3})\] ")
SHA = re.compile(r"[0-9a-f]{40}")


def github_json(endpoint):
    return json.loads(subprocess.check_output(["gh", "api", endpoint], text=True))


def require_repo(repository):
    if repository not in REPOSITORIES:
        raise ValueError(f"Неизвестный репозиторий TutorFlow: {repository}")
    return repository


def sections(body):
    cleaned = re.sub(r"<!--.*?-->", "", body or "", flags=re.S)
    matches = re.split(r"^##+ (.+?)\s*$", cleaned, flags=re.M)
    return {heading: value.strip() for heading, value in zip(matches[1::2], matches[2::2], strict=True)}


def issue_refs(body, repository):
    body = re.sub(r"<!--.*?-->", "", body or "", flags=re.S)
    refs = {(require_repo(repo or repository), int(number)) for repo, number in ISSUE_REF.findall(body)}
    refs.update((repo, int(number)) for repo, number in ISSUE_URL.findall(body) if repo in REPOSITORIES)
    return refs


def github_issue(repository, number, *, parent=True):
    require_repo(repository)
    issue = github_json(f"repos/{repository}/issues/{number}")
    if "pull_request" in issue:
        raise ValueError(f"{repository}#{number} является PR")
    issue["_repository"] = repository
    if parent and re.match(r"^\[BR-", issue["title"]):
        value = github_json(f"repos/{repository}/issues/{number}/parent")
        parent_repo = urlparse(value["repository_url"]).path.removeprefix("/repos/")
        issue["parent"] = github_issue(parent_repo, value["number"], parent=False)
    return issue


def validate_issue(issue, requirements_root):
    title = issue["title"]
    match = REQ_ID.match(title)
    if not match:
        if title.startswith(("[UC-", "[BR-")) or not title.strip():
            raise ValueError("Некорректный ID или пустое название Issue")
        return
    identifier = match[1]
    _, content = find_requirement(requirements_root, identifier)
    fields = sections(issue.get("body"))
    if not fields.get("Критерии приёмки") and not fields.get("Критерии готовности"):
        raise ValueError(f"{identifier}: отсутствуют критерии")
    if identifier.startswith("UC-"):
        name = content.splitlines()[0].split(" — ", 1)[1]
        if title != f"[{identifier}] {name}":
            raise ValueError(f"{identifier}: название не соответствует сценарию")
    else:
        rule = RULE_PATTERN.fullmatch(content)
        parent = issue.get("parent")
        if not rule or not parent:
            raise ValueError(f"{identifier}: нужна нативная родительская Issue UC")
        validate_issue(parent, requirements_root)
        if not any(parent["title"].startswith(f"[UC-{uc.removeprefix('UC-')}] ")
                   for uc in rule[4].split("/")):
            raise ValueError(f"{identifier}: родитель не соответствует BR")


def dependabot_pr(pull, repository):
    return (pull.get("user", {}).get("login") == "dependabot[bot]"
            and pull.get("user", {}).get("id") == DEPENDABOT_USER_ID
            and pull.get("user", {}).get("type") == "Bot"
            and pull.get("head", {}).get("repo", {}).get("full_name") == repository
            and pull.get("head", {}).get("ref", "").startswith("dependabot/"))


def paged(endpoint):
    sep = "&" if "?" in endpoint else "?"
    for page in range(1, 101):
        batch = github_json(f"{endpoint}{sep}per_page=100&page={page}")
        yield from batch
        if len(batch) < 100:
            return
    raise ValueError("GitHub вернул слишком большой набор объектов")


def check_pr(repository, pull, requirements_root):
    if pull["base"]["ref"] != "main":
        raise ValueError("PR должен быть направлен в main")
    if dependabot_pr(pull, repository):
        if not pull.get("title") or not pull.get("body"):
            raise ValueError("У Dependabot отсутствует описание")
        return
    fields = sections(pull.get("body"))
    if not pull.get("draft") and not fields.get("Изменения"):
        raise ValueError("В готовом PR опиши изменения")
    if not pull.get("draft") and not fields.get("Проверки"):
        raise ValueError("В готовом PR укажи фактические ручные проверки и ограничения")
    refs = issue_refs(pull.get("body"), repository)
    tasks = {}
    def task(ref):
        if ref not in tasks:
            value = github_issue(*ref)
            validate_issue(value, requirements_root)
            tasks[ref] = value
        return tasks[ref]
    for ref in sorted(refs):
        task(ref)
    title_req = re.match(r"^((?:UC|BR)-\d{3}): ", pull["title"])
    if title_req:
        find_requirement(requirements_root, title_req[1])
        if not any(value["title"].startswith(f"[{title_req[1]}] ")
                   or (value.get("parent") or {}).get("title", "").startswith(f"[{title_req[1]}] ")
                   for value in tasks.values()):
            raise ValueError("PR с UC/BR должен ссылаться на соответствующую Issue")
    for identifier in re.findall(r"\b(?:UC|BR)-\d{3}\b", fields.get("Требования (BR/UC)", "")):
        find_requirement(requirements_root, identifier)
    count = 0
    for commit in paged(f"repos/{repository}/pulls/{pull['number']}/commits"):
        count += 1
        message = commit["commit"]["message"]
        if not CONVENTIONAL.match(message) and not re.match(r"^Merge (?:PR #[1-9]\d*:|branch |remote-tracking branch )", message):
            raise ValueError("Новый коммит не соответствует Conventional Commits")
        for ref in issue_refs(message, repository):
            task(ref)
    if count != pull["commits"]:
        raise ValueError("GitHub вернул неполный список коммитов")


@contextmanager
def github_requirements(repository: str, sha: str) -> Iterator[Path]:
    if not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise ValueError("Требования должны читаться из точного SHA head")

    commit = github_json(f"repos/{repository}/git/commits/{sha}")
    tree = github_json(f"repos/{repository}/git/trees/{commit['tree']['sha']}?recursive=1")

    if tree.get("truncated"):
        raise ValueError("GitHub вернул неполное дерево требований")

    entries = []

    for entry in tree["tree"]:
        path = PurePosixPath(entry["path"])

        if not any(path.match(pattern) for pattern in (*RULE_DOCUMENTS, CASE_DOCUMENTS)):
            continue

        if path.is_absolute() or ".." in path.parts or path.parts[0] not in {"modules", "use-cases", "planned-business-rules.md"}:
            raise ValueError("Недопустимый путь документа требований")

        if entry["type"] != "blob" or entry["mode"] == "120000":
            raise ValueError("Документ требований не должен быть ссылкой или каталогом")

        if entry["size"] > GITHUB_REQUIREMENT_FILE_BYTE_LIMIT:
            raise ValueError("Превышен размер документа требований")

        entries.append(entry)

    if not entries or len(entries) > GITHUB_REQUIREMENT_FILE_LIMIT:
        raise ValueError("Недопустимое количество документов требований")

    if sum(entry["size"] for entry in entries) > GITHUB_REQUIREMENT_BYTE_LIMIT:
        raise ValueError("Превышен общий размер документов требований")

    total_size = 0

    with TemporaryDirectory(prefix="tutorflow-requirements-") as temporary:
        root = Path(temporary)

        for entry in entries:
            blob = github_json(f"repos/{repository}/git/blobs/{entry['sha']}")

            if blob["encoding"] != "base64":
                raise ValueError("Неизвестная кодировка документа требований")

            content = base64.b64decode("".join(blob["content"].splitlines()), validate=True)
            total_size += len(content)

            if (
                len(content) > GITHUB_REQUIREMENT_FILE_BYTE_LIMIT
                or total_size > GITHUB_REQUIREMENT_BYTE_LIMIT
            ):
                raise ValueError("Превышен фактический размер документов требований")

            path = root / entry["path"]

            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content.decode("utf-8"), encoding="utf-8")

        yield root


def publish_contract_status(repository, sha, state):
    payload = {
        "state": state,
        "context": "relationships",
        "description": {
            "pending": "Проверяются актуальные связи Issues и PR",
            "success": "Issues, PR, связи и коммиты проверены",
            "failure": "Нарушен контракт: см. workflow GitHub contracts",
        }[state],
        "target_url": f"https://github.com/{repository}/actions/workflows/relationships.yml",
    }

    subprocess.run(
        ["gh", "api", f"repos/{repository}/statuses/{sha}", "--method", "POST", "--input", "-"],
        input=json.dumps(payload),
        text=True,
        check=True,
    )



def audit(repository, pull, publish):
    sha = pull["head"]["sha"]
    if not SHA.fullmatch(sha):
        raise ValueError("Некорректный SHA PR")
    if publish:
        publish_contract_status(repository, sha, "pending")
    error = None
    try:
        # The PR supplies only bounded Markdown data; Python comes from trusted main.
        source = github_requirements(repository, sha) if repository == f"{ORG}/docs" else nullcontext(DOCS)
        with source as requirements_root:
            check_pr(repository, pull, requirements_root)
    except (ValueError, KeyError, OSError, subprocess.CalledProcessError) as exc:
        error = str(exc)
    current = github_json(f"repos/{repository}/pulls/{pull['number']}")
    if current["head"]["sha"] != sha:
        raise ValueError("Head PR изменился во время проверки")
    if publish:
        publish_contract_status(repository, sha, "failure" if error else "success")
    if error:
        raise ValueError(f"PR #{pull['number']}: {error}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository", required=True, choices=sorted(REPOSITORIES - {f"{ORG}/tutorflow"}))
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--event", type=Path)
    mode.add_argument("--pr", type=int)
    mode.add_argument("--issue", type=int)
    parser.add_argument("--publish", action="store_true")
    args = parser.parse_args()
    if args.issue:
        validate_issue(github_issue(args.repository, args.issue), DOCS)
        return
    number = args.pr
    if args.event:
        event = json.loads(args.event.read_text())
        if event.get("pull_request"):
            number = event["number"]
        elif event.get("inputs", {}).get("pull_request"):
            number = int(event["inputs"]["pull_request"])
    if number is not None and number <= 0:
        raise ValueError("Номер PR должен быть положительным")
    pulls = [github_json(f"repos/{args.repository}/pulls/{number}")] if number else list(paged(f"repos/{args.repository}/pulls?state=open"))
    failures = []
    for pull in pulls:
        try:
            audit(args.repository, pull, args.publish)
        except (ValueError, KeyError, OSError, subprocess.CalledProcessError) as exc:
            failures.append(str(exc))
    if failures:
        raise ValueError("\n".join(failures))
    print(f"Проверено PR: {len(pulls)}")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, OSError, subprocess.CalledProcessError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
