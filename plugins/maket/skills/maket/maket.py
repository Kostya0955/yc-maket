"""Maket preflight and local reference selection. Python 3.9+, stdlib only."""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from urllib.parse import parse_qs, urlsplit

HERE = Path(__file__).resolve().parent
VERSION = "1.3.0"
_spec = importlib.util.spec_from_file_location("cloudini", HERE / "cloudini.py")
cloudini = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cloudini)
REPO = "https://github.com/Kostya0955/yc-maket"
REMOTE = "https://raw.githubusercontent.com/Kostya0955/yc-maket/{revision}/plugins/maket/.codex-plugin/plugin.json"
PLUGIN = "maket@yc-maket"
HOME = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")


def version(v):
    if not isinstance(v, str) or not re.fullmatch(r"(?:0|[1-9]\d*)(?:\.(?:0|[1-9]\d*)){2}", v):
        raise ValueError("Invalid stable version")
    return tuple(map(int, v.split(".")))


def output(*cmd, timeout=12):
    # Codex can remove the version directory that launched us during upgrade.
    result = subprocess.run(cmd, check=True, capture_output=True, timeout=timeout,
                            cwd=HOME if HOME.is_dir() else Path.home(),
                            env=dict(os.environ, GIT_TERMINAL_PROMPT="0"))
    return result.stdout


def run(*cmd, timeout=12):
    return json.loads(output(*cmd, timeout=timeout))


def request_json(url):
    return run("curl", "-q", "--fail", "--silent", "--max-time", "5",
               "--max-filesize", "32768", "--proto", "=https", url, timeout=7)


def published():
    # Raw /main/ can lag after a release. Read the immutable manifest for this HEAD.
    try:
        head = output("git", "-c", "credential.helper=", "ls-remote", "--refs", "--exit-code",
                      REPO + ".git", "refs/heads/main", timeout=6)
    except (OSError, subprocess.SubprocessError):
        ref = request_json("https://api.github.com/repos/Kostya0955/yc-maket/git/ref/heads/main")
        if ref["ref"] != "refs/heads/main" or ref["object"]["type"] != "commit":
            raise ValueError("Unexpected API response")
        revision = ref["object"]["sha"]
    else:
        match = re.fullmatch(rb"([0-9a-f]{40})\trefs/heads/main", head.strip())
        if not match:
            raise ValueError("Unexpected branch response")
        revision = match[1].decode("ascii")
    if not re.fullmatch(r"[0-9a-f]{40}", revision):
        raise ValueError("Invalid branch revision")
    data = request_json(REMOTE.format(revision=revision))
    if data["name"] != "maket":
        raise ValueError("Unexpected manifest")
    version(data["version"])
    return data["version"]


def installed():
    rows = run("codex", "plugin", "list", "--marketplace", "yc-maket", "--json")["installed"]
    items = [i for i in rows if i["pluginId"] == PLUGIN and i["installed"] and i["enabled"]]
    if len(items) != 1:
        raise ValueError("Expected one enabled maket@yc-maket installation")
    item = items[0]
    source = item["marketplaceSource"]
    if source["sourceType"] != "git" or source["source"].removesuffix(".git").lower() != REPO.lower():
        raise ValueError("Unexpected marketplace origin")
    version(item["version"])
    return item["version"]


def active_path(v):
    folder = HOME / "plugins" / "cache" / "yc-maket" / "maket" / v
    manifest = json.loads((folder / ".codex-plugin/plugin.json").read_text(encoding="utf-8"))
    path = folder / "skills/maket"
    if manifest["name"] != "maket" or manifest["version"] != v or not (path / "SKILL.md").is_file():
        raise ValueError("Plugin cache does not match the installed version")
    return path


def preflight(remote):
    if version(remote) <= version(VERSION):
        return "current", VERSION, HERE
    # A previous invocation may already have upgraded the plugin in this chat.
    actual = installed()
    if version(actual) < version(remote):
        run("codex", "plugin", "marketplace", "upgrade", "yc-maket", "--json", timeout=60)
        actual = installed()
        if version(actual) < version(remote):
            run("codex", "plugin", "add", PLUGIN, "--json", timeout=60)
            actual = installed()
    if version(actual) < version(remote):
        raise ValueError("Installed plugin is older than the published version")
    return "reload", actual, active_path(actual)


PATTERNS = {
    "shell": "Оболочка Console",
    "list": "Список ресурсов",
    "overview": "Карточка ресурса и свойства",
    "form": "Полноэкранная форма",
    "empty": "Первый ресурс, ошибка и завершение работы сервиса",
    "monitoring": "Мониторинг",
    "catalog": "Рабочие пространства и каталоги",
    "menu": "Отступы выпадающего меню",
    "file": "Выбор и снятие файла",
}


def normalize(value):
    value = value.strip().casefold()
    if "://" in value:
        url = urlsplit(value)
        value = url.path if url.hostname in ("console-preprod.yandex.cloud","console.yandex.cloud") else (url.hostname or "") + url.path
        tab = parse_qs(url.query).get("tab",[""])[0]
        if re.fullmatch(r"[a-z0-9_-]+",tab):
            value += "?tab="+tab
    value = re.sub(r"^/?folders/[^/]+/", "", value).strip("/")
    return re.sub(r"(^|/)cluster/[^/?]+", r"\1cluster/{id}", value)


def entries(text):
    # Records remain in the Markdown source, including dated notes above the tables.
    for block in text.split("\n\n"):
        if block.startswith("|"):
            for row in block.splitlines():
                if row.startswith("|") and "`" in row:
                    yield row
        elif not block.startswith(("#", "Маршруты без домена")) and "`" in block:
            yield block


def routes(block):
    for raw in re.findall(r"`([^`]+)`", block):
        multi = re.search(r"\{([a-z-]+(?:,[a-z-]+)+)\}", raw)
        choices = multi[1].split(",") if multi else [""]
        for choice in choices:
            yield normalize(raw.replace(multi[0], choice) if multi else raw)


def lookup(query, width, kinds, limit=4, root=HERE, state="", *, device=None,
           env="preprod", theme="light", service=None, note=None):
    refs = root / "references"
    services = (refs / "services.md").read_text(encoding="utf-8")
    patterns = (refs / "patterns.md").read_text(encoding="utf-8")
    sections = {s.partition("\n")[0]: s.partition("\n")[2].strip()
                for s in patterns.split("\n## ")[1:]}
    key = normalize(query)
    if "://" in query:
        host = urlsplit(query.strip()).hostname
        if host in ("console.yandex.cloud","console-preprod.yandex.cloud"):
            env = "prod" if host=="console.yandex.cloud" else "preprod"
    device = device or ("touch" if width < 768 else "desktop")
    index, status = cloudini.current()
    extra = cloudini.report(index, status)
    if index:
        try:
            extra.update(cloudini.lookup(index,key,width,env,state,device,theme,note,service))
        except cloudini.ERRORS:
            extra = {"status":"invalid-cache"}
    if env != "preprod":
        return dict(width=width,match="none",total=0,state_mentioned=None,records=[],patterns={},cloudini=extra)
    matches = []
    for line in entries(services):
        exact = bool(key) and key in routes(line)
        if not exact and (not key or key not in line.casefold()):
            continue
        same_width = bool(re.search(rf"(?<!\d){width}\s*×", line))
        state_match = bool(state) and state.casefold() in line.casefold()
        table_row = line.startswith("|") and width == 1280
        matches.append((exact, state_match, same_width or table_row, line.startswith("|"), line))
    matches.sort(key=lambda hit: hit[:4], reverse=True)
    names = list(dict.fromkeys(kinds))
    if not names and width >= 1024 and matches and "Колонки" in matches[0][-1]:
        names.append("list")
    if width >= 1024 and names and "shell" not in names and names[0] in ("list", "overview", "form"):
        names.insert(0, "shell")
    return {
        "cloudini": extra,
        "width": width,
        "match": "route" if matches and matches[0][0] else "text" if matches else "none",
        "total": len(matches),
        "state_mentioned": any(r[1] for r in matches[:limit]) if state else None,
        "records": [r[-1] for r in matches[:limit]],
        "table_scope": "11.12.2026, desktop 1280 × 720, светлая тема, если строка не уточняет иначе",
        "patterns": {n: sections[PATTERNS[n]] for n in names},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("start", "lookup", "connect", "status"))
    parser.add_argument("query", nargs="?", default="")
    parser.add_argument("--width", type=int, default=1280)
    parser.add_argument("--state", default="", help="Prefer records mentioning this state")
    parser.add_argument("--kind", choices=list(PATTERNS), action="append", default=[])
    parser.add_argument("--machine", type=Path)
    parser.add_argument("--vault", type=Path)
    parser.add_argument("--device", choices=("desktop","touch"))
    parser.add_argument("--env", choices=("preprod","prod"), default="preprod")
    parser.add_argument("--theme", choices=("light","dark"), default="light")
    parser.add_argument("--note", help="Exact vault note, e.g. Parts/DefinitionList")
    parser.add_argument("--service", help="Disambiguate a shared route")
    args = parser.parse_args()
    if args.width < 1:
        parser.error("width must be positive")
    if args.action == "connect":
        if not (args.machine and args.vault):
            parser.error("connect requires --machine and --vault")
        try:
            index = cloudini.connect(args.machine,args.vault)
        except cloudini.ERRORS as error:
            print(json.dumps({"status":"connect-failed","error":type(error).__name__,
                              "reason":str(error) if type(error) is ValueError else "Check sources and access"}))
            return 1
        print(json.dumps(cloudini.report(index,"current")))
        return 0
    if args.action == "status":
        print(json.dumps(cloudini.report(*cloudini.current())))
        return 0
    started = time.monotonic()
    if args.action == "start":
        remote = None
        try:
            remote = published()
            status, v, path = preflight(remote)
        except (OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.SubprocessError) as error:
            print(json.dumps({"status": "update_failed" if remote else "unverified",
                              "local": VERSION, "remote": remote, "error": type(error).__name__,
                              "step": getattr(error, "cmd", ["manifest or installation"])[0]}))
            return 2
        print(json.dumps({"status": status, "version": v, "remote": remote, "skill": str(path / "SKILL.md"),
                          "ms": round((time.monotonic()-started)*1000)}, ensure_ascii=False))
        if status == "reload":
            return 0
    if args.query or args.kind or args.note:
        print(json.dumps(lookup(args.query,args.width,args.kind,state=args.state,
                                device=args.device,env=args.env,theme=args.theme,
                                service=args.service,note=args.note), ensure_ascii=False, indent=2))
    else:
        print(json.dumps(cloudini.report(*cloudini.current())))
    return 0


if __name__ == "__main__":
    sys.exit(main())
