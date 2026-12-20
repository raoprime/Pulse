"""Stable launcher support. Releases are isolated from settings and the running app."""
import ast
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
import threading
from urllib.parse import urlsplit
import zipfile

ROOT = Path(__file__).resolve().parent
STORE = ROOT / ".pulse-releases"
LOCK = threading.Lock()
LIMIT = 64 * 1024 * 1024
REQUIRED = {"pulse/__init__.py", "pulse/server.py", "pulse/agent.py",
            "static/index.html", "static/app.js", "static/styles.css"}


def version(value):
    if not isinstance(value, str) or not re.fullmatch(r"(?:0|[1-9]\d{0,5})(?:\.(?:0|[1-9]\d{0,5})){2}", value):
        raise ValueError("Expected a version such as 0.4.0.")
    return tuple(map(int, value.split(".")))


def location(key):
    if key == "base":
        return ROOT
    if not re.fullmatch(r"build-[a-z0-9_]{8}", key):
        raise ValueError("Invalid release identifier.")
    return STORE / key


def state():
    path = STORE / "active.json"
    return json.loads(path.read_text("utf8")) if path.exists() else {"selected":"base", "previous":None}


def select(key, previous):
    STORE.mkdir(exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=STORE, delete=False) as out:
        json.dump(dict(selected=key, previous=previous), out)
    os.replace(out.name, STORE / "active.json")


def activate(base=False):
    key = "base" if base else state()["selected"]
    path = location(key)
    if key != "base" and all((path / name).is_file() for name in REQUIRED):
        sys.path.insert(0, str(path))


def read_version(path):
    tree = ast.parse((path / "pulse/__init__.py").read_text("utf8"))
    for entry in tree.body:
        if isinstance(entry, ast.Assign) and getattr(entry.targets[0], "id", "") == "__version__":
            value = ast.literal_eval(entry.value)
            version(value)
            return value
    raise ValueError("Missing package version.")


def fetch(name, limit):
    feed = os.environ.get("PULSE_UPDATE_URL", "").rstrip("/")
    if feed:
        import httpx
        url = urlsplit(feed)
        if url.scheme != "https" or not url.hostname or url.username or url.query or url.fragment:
            raise ValueError("Configure a trusted HTTPS release directory.")
        data = bytearray()
        with httpx.stream("GET", feed+"/"+name, timeout=12, follow_redirects=False) as response:
            response.raise_for_status()
            for block in response.iter_bytes(65536):
                data.extend(block)
                if len(data) > limit:
                    raise ValueError("Release file too large.")
        return bytes(data)
    path = ROOT / "updates" / name
    if not path.is_file():
        raise ValueError("No local release found. Add the release files to Pulse’s updates folder.")
    with path.open("rb") as src:
        data = src.read(limit+1)
    if len(data) > limit:
        raise ValueError("Release file too large.")
    return data


def unpack(data, expected):
    STORE.mkdir(exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix="build-", dir=STORE))
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            items = archive.infolist()
            if len(items) > 2000 or sum(i.file_size for i in items) > 128*1024*1024:
                raise ValueError("Release expands beyond allowed size.")
            seen = set()
            for item in items:
                name = item.filename
                if item.is_dir():
                    continue
                parts = name.split("/")
                if (parts[0] not in {"pulse","static","skills","assets"} or len(parts)<2
                        or any(not re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9_.-]*", p)
                               or p.endswith(".") or (os.path.isreserved(p) if hasattr(os.path, "isreserved")
                                                       else Path(p).is_reserved()) for p in parts)
                        or name.lower() in seen):
                    raise ValueError("Invalid or duplicate release path.")
                seen.add(name.lower())
                dest = folder.joinpath(*parts)
                dest.parent.mkdir(parents=True, exist_ok=True)
                raw = archive.read(item)
                if name.endswith(".py"):
                    compile(raw, name, "exec")
                dest.write_bytes(raw)
            if not REQUIRED <= seen or read_version(folder) != expected:
                raise ValueError("Incomplete release or incorrect version.")
        return folder.name
    except BaseException:
        shutil.rmtree(folder)
        raise


def update(action, running, approved=""):
    with LOCK:
        current = state()
        selected, previous = current["selected"], current["previous"]
        if action == "rollback":
            if not previous:
                raise ValueError("No previous release available.")
            read_version(location(previous))
            select(previous, selected)
            return update_status(running)
        info = update_status(running)
        if action == "status":
            return info
        if action not in ("check", "install") or info["pending"]:
            raise ValueError("Restart Pulse before checking again.")
        manifest = json.loads(fetch("release.json", 32768))
        latest = manifest["version"]
        available = version(latest) > version(running)
        digest = manifest["sha256"]
        if not isinstance(digest, str) or not re.fullmatch("[a-f0-9]{64}", digest):
            raise ValueError("Missing or invalid release checksum.")
        if action == "check":
            return dict(info, latest=latest, available=available, digest=digest,
                        notes=str(manifest.get("notes",""))[:500])
        if not available or approved != latest+"-"+digest:
            raise ValueError("Release changed. Check again before installing.")
        data = fetch("pulse-"+latest+".zip", LIMIT)
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError("Download failed integrity check. Current version unchanged.")
        key = unpack(data, latest)
        select(key, selected)
        return update_status(running)


def update_status(running):
    s = state()
    selected = read_version(location(s["selected"]))
    previous = read_version(location(s["previous"])) if s["previous"] else None
    return dict(running=running, selected=selected, previous=previous, pending=running!=selected,
                source="Online" if os.environ.get("PULSE_UPDATE_URL") else "Local folder")
