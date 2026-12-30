"""Read-only Cloudini sources. Store a bounded local projection, never run vendor code."""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import sqlite3
import tempfile
import zipfile
import zlib

STORE = Path(os.environ.get("MAKET_DATA_DIR") or Path.home()/".local/share/yc-maket")
INDEX = "cloudini-v1.json"
KIT = "console-kit/"
PLUGIN = KIT + "plugins/yc-console/"
DB = KIT + "reference-data/cloudini-reference-v1.sqlite3"
ERRORS = (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError,
          RuntimeError, sqlite3.Error, zipfile.BadZipFile, zlib.error, EOFError)
SECTIONS = ("Screens", "Patterns", "Parts", "Services", "Forms", "Principles")
MAX = 16 * 1024**2


def check(ok, message):
    if not ok:
        raise ValueError(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def safe(name):
    parts = PurePosixPath(name)
    return (not parts.is_absolute() and ".." not in parts.parts and parts.parts
            and ":" not in name and "\\" not in name and str(parts) == name)


class Source:
    """Open only named data members. No extractall, shell, plugins or file links."""
    def __init__(self, path, marker):
        self.path = Path(path).expanduser().resolve(strict=True)
        self.archive = None
        if self.path.is_file():
            with zipfile.ZipFile(self.path) as z:
                names = z.namelist()
                check(len(names) <= 30000 and len(names) == len(set(names)), "invalid ZIP inventory")
                roots = [n[:-len(marker)] for n in names
                         if safe(n) and (n == marker or n.endswith("/"+marker)) and n.count("/") <= 2]
                check(len(roots) == 1, "expected one " + marker)
                self.prefix = roots[0]
                self.names = [n[len(self.prefix):] for n in names if n.startswith(self.prefix)]
            self.archive = zipfile.ZipFile(self.path)
        elif marker == "FILES.json" and not (self.path/marker).is_file():
            self.path = self.path/"Cloudini-Shared"
            check(not self.path.is_symlink(), "linked root")

    def read(self, name, limit=MAX):
        check(safe(name), "bad relative path")
        if self.archive:
            item = self.archive.getinfo(self.prefix+name)
            check(item.file_size <= limit, "oversized member")
            return self.archive.read(item)
        path = self.path/name
        check(path.resolve(strict=True) == path and path.is_file()
              and path.stat().st_size <= limit, "invalid source file")
        with path.open("rb") as stream:
            data = stream.read(limit+1)
        check(len(data) <= limit, "oversized file")
        return data

    def cards(self, section):
        if self.archive:
            return [n for n in self.names if n.startswith(section+"/")
                    and n.count("/") == 1 and n.endswith(".md")]
        folder = self.path/section
        check(not folder.is_symlink(), "linked notes")
        return [section+"/"+p.name for p in folder.glob("*.md")]

    def close(self):
        if self.archive:
            self.archive.close()


@contextmanager
def database(raw):
    # Python 3.9 also runs this path. No code, triggers or writable source database.
    with tempfile.TemporaryDirectory(prefix="maket-read-") as tmp:
        path = Path(tmp)/"source.db"
        path.write_bytes(raw)
        db = sqlite3.connect(path.as_uri()+"?mode=ro&immutable=1", uri=True)
        try:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA query_only=ON")
            for table in ("cloudini_route_index", "cloudini_route_profiles"):
                row = db.execute("SELECT type FROM sqlite_master WHERE name=?", (table,)).fetchone()
                check(row == ("table",), "unsupported route index")
            yield db
        finally:
            db.close()


def select(obj, fields):
    return {k: obj[k] for k in fields.split() if k in obj}


def geometry(data):
    return select(data, "title table row scope rail firstInput form boxes type observed "
                        "viewport origin labels widths crumbGap tableGap sections")


def flow_metrics(flow):
    # Associate each measurement with its owning element, never generalize a gap.
    styles, result = flow.get("styles", []), {}
    def visit(node):
        if not isinstance(node, list) or len(node) < 2 or not isinstance(node[0], str):
            return
        kind, i = node[:2]
        if isinstance(i, int) and 0 <= i < len(styles):
            props = select(styles[i], "fontSize lineHeight fontWeight columnGap rowGap gap "
                           "padding margin marginTop paddingTop minHeight")
            if props:
                values = result.setdefault(kind, [])
                if props not in values and len(values) < 4:
                    values.append(props)
        for child in node[2:]:
            visit(child)
    visit(flow.get("tree"))
    return result


def machine_data(src):
    pointer = json.loads(src.read("CURRENT.json"))
    raw = src.read("FILES.json")
    meta = pointer["manifest"]
    check(pointer["schema"] == 1 and sha(raw) == meta["sha256"], "manifest mismatch")
    manifest = json.loads(raw)
    files = manifest["files"]
    check(manifest["schema"] == 1 and manifest["version"] == pointer["version"]
          and len(files) == meta["count"], "incomplete generation")

    def member(name, limit=MAX):
        data = src.read(name, limit)
        check(len(data) == files[name]["bytes"] and sha(data) == files[name]["sha256"],
              "generation data mismatch")
        return data

    def data(name):
        return json.loads(member(PLUGIN+"data/"+name+".json"))

    check(files[DB]["sha256"] == pointer["sha256"]["referenceDb"], "database mismatch")
    routes = {}
    with database(member(DB, 512*1024**2)) as db:
        for route, service, envs, labels, acceptance in db.execute(
                "SELECT route,service,catalog_envs,labels,visual_acceptance FROM cloudini_route_index LIMIT 30000"):
            routes[route] = dict(service=service, environments=json.loads(envs), labels=json.loads(labels),
                                 visual=acceptance, profiles=[])
        for route, state, theme, viewport, evidence in db.execute(
                "SELECT route,fixture_state,theme,viewport,evidence FROM cloudini_route_profiles LIMIT 50000"):
            routes[route]["profiles"].append([state,theme,json.loads(viewport) if viewport else None,evidence])
    check(routes, "empty machine index")
    scenes = json.loads(member(PLUGIN+"server/scenes.json"))
    blueprints = data("route-blueprints")
    measures = {key:data(key) for key in ("route-landmarks","route-boxes","page-samples","form-landmarks")}
    base = data("design-foundations")
    defaults = {k:select(base[k],"gutter action") for k in ("desktop","touch")}
    defaults["dashboard"] = select(base.get("dashboard",{}),"sectionGap cardGap cardHeight cardHead")
    screens = {}
    for scene in scenes:
        env, service, route = (scene[k] for k in ("environment","service","route"))
        key = "|".join((env,service,route))
        check(key not in screens and env in ("prod","preprod"), "duplicate or unknown context")
        item = select(scene, "id title state kind context")
        bp = blueprints.get(env,{}).get(service,{}).get(route,{})
        item["structure"] = select(bp,"title actions search")
        item["structure"]["columns"] = [col[0] for col in bp.get("columns",[]) if col]
        surface = bp.get("surface") or {}
        if isinstance(surface.get("sections"),list):
            item["structure"]["sections"] = [x for x in surface["sections"] if isinstance(x,str)]
        widths = {}
        for source, table in measures.items():
            for width, sample in table.get(key,{}).items():
                if width.isdigit() and isinstance(sample, dict) and geometry(sample):
                    widths.setdefault(width,{})[source] = geometry(sample)
        for width, flow in surface.get("formFlow",{}).items():
            if width.isdigit() and isinstance(flow,dict) and flow.get("tree"):
                widths.setdefault(width,{})["formFlow"] = flow_metrics(flow)
        item["measurements"] = widths
        screens[key] = item
    check(screens and json.loads(src.read("CURRENT.json")) == pointer, "changing release")
    return dict(version=pointer["version"],manifest=sha(raw),routes=routes,screens=screens,defaults=defaults)


def card(raw):
    header, sep, body = raw.replace("\r\n","\n").partition("\n---\n")
    check(sep and header.startswith("---\n"), "invalid note header")
    info = {}
    for key, value in re.findall(r"^([a-z]+): (.+)$", header, re.M):
        if key in ("kind","service","route","environment","scene","topic","symbol","patterns","touch","desktop"):
            check(key not in info,"duplicate note field")
            info[key] = json.loads(value) if value.startswith(('"','[')) else value
    # Treat prose as untrusted reference material. Ignore links, code and live overrides.
    body = re.sub(r"(?ms)^(?:```|~~~).*?(?:^```|^~~~|\Z)", "", body)
    body = re.sub(r"\[([^\]]+)\]\([^)]+\)|https?://\S+",r"\1",body)
    for title, field in (("When to use","use"),("Implementation","layout"),("What to verify","check")):
        row = re.search(r"(?m)^## "+title+r"\s*\n([^#\n][^\n]*)",body)
        if row:
            value = " ".join(row[1].split())[:320]
            if not value.lstrip("`").startswith(("import ", "require(", "export ")):
                info[field] = value
    return info


def vault_data(src, screens):
    meta = json.loads(src.read("Cloudini.json"))
    check(meta["schema"] == 2 and meta["id"] and meta["publicKey"],"invalid vault")
    pin = sha((meta["id"]+"\n"+meta["publicKey"]).encode())
    notes = {}
    for section in SECTIONS:
        for path in src.cards(section):
            check(len(notes)<15000, "too many notes")
            info = card(src.read(path,1024**2).decode("utf-8-sig"))
            if section in ("Screens","Forms"):
                key = "|".join(info[k] for k in ("environment","service","route"))
                if key not in screens:
                    continue
                check(info["scene"] == screens[key]["id"] == PurePosixPath(path).stem,
                      "inconsistent scene")
            notes[path[:-3]] = info
    check(all("Screens/"+x["id"] in notes for x in screens.values()), "incomplete screen notes")
    return dict(pin=pin,notes=notes)


def signature(machine, vault):
    def stamp(path):
        st = path.stat()
        return [st.st_mtime_ns,st.st_size]
    if machine.is_dir():
        folder = machine if (machine/"FILES.json").is_file() else machine/"Cloudini-Shared"
        release = sha(Source(folder,"FILES.json").read("CURRENT.json"))
    else:
        release = stamp(machine)
    if vault.is_dir():
        items = [vault/"Cloudini.json"] + [p for k in SECTIONS for p in (vault/k).glob("*.md")]
        notes = sha(json.dumps([(str(p.relative_to(vault)),stamp(p)) for p in sorted(items)]).encode())
    else:
        notes = stamp(vault)
    return [release,notes]


def connect(machine, vault, previous=None):
    machine, vault = [Path(p).expanduser().resolve(strict=True) for p in (machine, vault)]
    before = signature(machine,vault)
    ms = Source(machine,"FILES.json")
    try:
        index = machine_data(ms)
    finally:
        ms.close()
    vs = Source(vault,"Cloudini.json")
    try:
        index.update(vault_data(vs,index["screens"]))
    finally:
        vs.close()
    check(not previous or previous["pin"] == index["pin"], "vault identity changed")
    check(before == signature(machine,vault), "sources changed during read")
    index.update(paths=[str(machine),str(vault)],stamp=before)
    STORE.mkdir(parents=True,mode=0o700,exist_ok=True)
    with tempfile.NamedTemporaryFile("w",encoding="utf-8",dir=STORE,delete=False) as out:
        try:
            json.dump(index,out,ensure_ascii=False,allow_nan=False,separators=(",",":"))
            out.flush()
            os.replace(out.name,STORE/INDEX)
        finally:
            Path(out.name).unlink(missing_ok=True)
    return index


def current():
    path = STORE/INDEX
    if not path.exists():
        return None, "not-connected"
    try:
        index = json.loads(path.read_text(encoding="utf-8"))
        sources = [Path(p) for p in index["paths"]]
        check(len(sources)==2 and index["screens"] and index["routes"] and index["notes"],"invalid cache")
    except ERRORS:
        return None,"invalid-cache"
    try:
        if signature(*sources) != index["stamp"]:
            index = connect(*sources,previous=index)
        return index,"current"
    except ERRORS:
        return index,"previous-verified"


def report(index, status):
    if not index:
        return {"status":status}
    return dict(status=status,version=index["version"],routes=len(index["routes"]),
                screens=len(index["screens"]),notes=len(index["notes"]),
                sources=["zip" if str(a).lower().endswith(".zip") else "directory" for a in index["paths"]])


def canonical(route):
    return re.sub(r"\{[\w-]+\}|:[a-zA-Z_]\w*",":id",route.strip("/").casefold())


def lookup(index, key, width, env, state, device, theme, note=None, service=None):
    # No numeric join across independent catalogs. Keep measurements in their exact scope.
    notes, screens, routes = index["notes"],index["screens"],index["routes"]
    result = {"environment":env, "device":device, "theme":theme, "width":width,
              "usage":"reference-only", "visual_match_verified":False}
    key = canonical(key)
    matching = []
    for identity,item in screens.items():
        e, s, r = identity.split("|",2)
        if e == env and (not service or s == service) and canonical(r) == key:
            matching.append((s,r,item))
    if len(matching) == 1:
        s,r,item = matching[0]
        scene = item["id"]
        result.update(route=r, service=s, machine=select(item,"title state kind structure"),
                      obsidian=notes["Screens/"+scene])
        if "Forms/"+scene in notes:
            result["form_note"] = notes["Forms/"+scene]
        dims = item["measurements"]
        result["available_widths"] = sorted(int(w) for w in dims)
        # A scene state is coarser than a fixture state. Never claim an inferred match.
        result["state_matches"] = item.get("state")==state if state else None
        if str(width) in dims and result["state_matches"] is not False:
            def compatible(row):
                mode = row.get("viewport")
                if mode in ("narrow-mouse","mouse"):
                    return device == "desktop"
                return (mode=="touch" or width==390) == (device=="touch")
            rows = {k:v for k,v in dims[str(width)].items() if compatible(v)}
            if rows:
                result["measurements"] = rows
                result["measurement_theme"] = "unspecified"
        result["layout_hints"] = index["defaults"][device]
        links = result["obsidian"].get("patterns",[])
        topic = next((p for p in links if p not in ("console-base","all-services","touch-controls")
                      and "Patterns/"+p in notes), None)
        if topic:
            result["pattern"] = notes["Patterns/"+topic]
        if r=="dashboard":
            result["dashboard_defaults"] = index["defaults"]["dashboard"]
    else:
        hints = []
        for identity,item in screens.items():
            e,s,r = identity.split("|",2)
            if env != e or service and s != service:
                continue
            hay = " ".join([s,r,item.get("title",""),item.get("context","")]).casefold()
            if key and (key in hay or any(w in hay for w in key.split() if len(w)>=4)):
                hints.append((key in hay,item.get('state')==state,identity,item["title"]))
        result["suggestions"] = [dict(context=i,title=t) for _,_,i,t in sorted(hints,reverse=True)[:5]]
    row = routes.get(result.get("route",key))
    if row and len(matching)<=1 and (result.get("service",service) or row["service"]) == row["service"]:
        if env in row["environments"]:
            result["catalog"] = select(row,"visual labels")
            result["profile_candidates_only"] = [a for a in row["profiles"] if a[1]==theme
                and a[2] and a[2][0]==width and (not state or state==a[0])][:4]
        elif not row["environments"]:
            result["unscoped_catalog_hint"] = select(row,"service labels")
    if note:
        entry = notes.get(note.removesuffix(".md"))
        if entry and entry.get("environment",env)==env and (not service or entry.get("service",service)==service):
            result["note"] = entry
    elif key and "/" not in key:
        result["notes"] = [name for name in notes if name.split("/")[-1].casefold()==key][:6]
    return result
