# Pulse updates

Launch Pulse with `python run.py`. Open **Settings → Pulse updates → Check for updates**. Review the release notes, choose **Install on restart**, and confirm. Quit Pulse fully and launch it again. The version in Settings should change. Use **Switch to** to undo the selection, then quit and reopen.

## Release source

By default Pulse reads `updates/release.json` and `updates/pulse-X.Y.Z.zip` beside the launcher. Copy both files from a trusted release into that folder. No network request is made in local mode.

For online checks, set the environment variable `PULSE_UPDATE_URL` to an HTTPS directory you control before launching Pulse. Serve both files directly from that directory without redirects. Checks happen on demand. The SHA-256 checksum detects a broken or changed download. It does not authenticate the publisher. Anyone controlling the directory can supply executable code. Keep write access restricted.

## Preparing a release

1. Update the three-part version in `pulse/__init__.py` in the base source tree.
2. Run `python -m unittest test_pulse test_updates` and `node --check static/app.js`.
3. Run `python build_release.py "Short release notes"`. Inspect the ZIP contents before sharing. The packager includes files from pulse, static, skills and assets, including custom skills.
4. Publish the ZIP from `dist` first, then its release.json. Keep the existing launcher, update_manager.py and Python dependencies compatible. Changes to those files require a manual installation.

## Recovery

Releases stay under `.pulse-releases` beside the launcher. Settings and task history stay in the Windows user profile. Switching versions does not migrate custom skills or undo database changes. To bypass a broken release, quit Pulse and run `python run.py --base`. Use Settings to switch back to the previous version. The original source files remain intact.
