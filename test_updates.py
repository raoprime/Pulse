import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile
import update_manager as u
from build_release import build


class Updates(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.multiple(u, ROOT=self.root, STORE=self.root / ".pulse-releases"))
        self.enterContext(patch.dict(os.environ, PULSE_UPDATE_URL=""))
        self.inbox = self.root / "updates"
        for name in u.REQUIRED:
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("", encoding="utf8")
        self.init = self.root / "pulse/__init__.py"
        self.init.write_text('__version__ = "0.10.0"')
        self.manifest = build(self.root, self.inbox)
        self.init.write_text('__version__ = "0.9.0"')
        self.zip = self.inbox / "pulse-0.10.0.zip"

    def install(self):
        return u.update("install", "0.9.0", "0.10.0-"+self.manifest["sha256"])

    def test_cycle(self):
        self.assertTrue(u.update("check", "0.9.0")["available"])
        self.assertTrue(self.install()["pending"])
        with patch.object(sys, "path", sys.path.copy()):
            u.activate()
            self.assertEqual(u.read_version(Path(sys.path[0])), "0.10.0")
        self.assertFalse(u.update("check","0.10.0")["available"])
        self.assertEqual(u.update("rollback","0.10.0")["selected"],"0.9.0")

    def test_bad_release(self):
        with self.assertRaises(ValueError):
            u.update("install","0.9.0","obsolete")
        self.zip.write_bytes(b"bad")
        with self.assertRaisesRegex(ValueError,"integrity"):
            self.install()
        self.assertEqual(u.state()["selected"],"base")

    def test_path(self):
        with zipfile.ZipFile(self.zip,"a") as z:
            z.writestr("pulse/../../bad.py", "pass")
        self.manifest["sha256"] = hashlib.sha256(self.zip.read_bytes()).hexdigest()
        (self.inbox/"release.json").write_text(json.dumps(self.manifest))
        with self.assertRaisesRegex(ValueError,"path"):
            self.install()
        self.assertEqual(list(u.STORE.iterdir()),[])

    def test_real_bundle(self):
        root = Path(__file__).resolve().parent
        manifest = build(root, self.inbox)
        ver = manifest["version"]
        key = u.unpack((self.inbox/f"pulse-{ver}.zip").read_bytes(), ver)
        self.assertEqual(u.read_version(u.location(key)),ver)
