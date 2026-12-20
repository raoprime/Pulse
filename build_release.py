"""Create the two trusted release files for distribution."""
import hashlib
import json
import os
from pathlib import Path
import sys
import zipfile

from update_manager import ROOT, read_version


def build(root: Path, output: Path, notes=""):
    ver = read_version(root)
    output.mkdir(parents=True, exist_ok=True)
    package = output / f"pulse-{ver}.zip"
    with zipfile.ZipFile(package, "w", zipfile.ZIP_DEFLATED) as archive:
        for directory in ("pulse", "static", "assets", "skills"):
            for path in sorted((root / directory).rglob("*")):
                relative = path.relative_to(root)
                if (path.is_file() and not path.is_symlink() and "__pycache__" not in relative.parts
                        and not any(part.startswith(".") for part in relative.parts)
                        and path.suffix.lower() not in (".pyc", ".env", ".db", ".log")):
                    archive.write(path, relative.as_posix())
    manifest = dict(version=ver, sha256=hashlib.sha256(package.read_bytes()).hexdigest(), notes=notes)
    temp = output / "release.json.tmp"
    temp.write_text(json.dumps(manifest, indent=2), encoding="utf8")
    os.replace(temp, output / "release.json")
    return manifest


if __name__ == "__main__":
    print(build(ROOT, ROOT / "dist", " ".join(sys.argv[1:])))
