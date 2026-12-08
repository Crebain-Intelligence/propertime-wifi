import fcntl
import hashlib
import json
import plistlib
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from mac_app import updater


class ReleaseTests(unittest.TestCase):
    def test_only_newer_stable_versions_are_offered(self):
        release = ("1.10.0", "ProperTime-WiFi-1.10.0.zip", "unused")
        with patch.object(updater, "latest_release", return_value=release), patch("builtins.print") as output:
            updater.main(["check", "app", "1.9.9"])
            updater.main(["check", "app", "1.10.0"])
            updater.main(["check", "app", "2.0.0"])
            output.assert_called_once_with("1.10.0")
            with self.assertRaises(updater.UpdateError):
                updater.main(["install", "app", "1.9.9", "1.9.10"])

    def test_release_requires_stable_tag_and_matching_asset_with_digest(self):
        name = "ProperTime-WiFi-1.10.0.zip"
        digest = "sha256:" + "a" * 64
        asset = dict(name=name, digest=digest, state="uploaded")
        release = dict(tag_name="v1.10.0", draft=False, prerelease=False, assets=[asset])
        with patch.object(updater, "gh", return_value=json.dumps(release)):
            self.assertEqual(updater.latest_release(), ("1.10.0", name, digest))
        for changes in [dict(prerelease=True), dict(draft=True), dict(tag_name="v1.10.0-rc1"),
                        dict(assets=[dict(asset, name="source.zip")]), dict(assets=[dict(asset, digest=None)])]:
            with self.subTest(changes=changes), patch.object(updater, "gh", return_value=json.dumps(dict(release, **changes))):
                with self.assertRaises(updater.UpdateError):
                    updater.latest_release()

    def test_corrupt_download_is_rejected_before_extraction(self):
        def download(*args):
            Path(args[-1]).write_bytes(b"corrupted")
        with tempfile.TemporaryDirectory() as work, patch.object(updater, "gh", side_effect=download):
            release = ("1.3.0", "release.zip", "sha256:" + hashlib.sha256(b"original").hexdigest())
            with self.assertRaisesRegex(updater.UpdateError, "SHA-256"):
                updater.stage_release(Path(work), release)


@unittest.skipUnless(sys.platform == "darwin", "Uses macOS atomic directory exchange")
class InstallTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.app = root / "installed.app"
        self.staged = root / "staged.app"
        for app, number in [(self.app, "1.2.0"), (self.staged, "1.3.0")]:
            (app / "Contents").mkdir(parents=True)
            info = dict(CFBundleIdentifier=updater.BUNDLE_ID, CFBundleShortVersionString=number)
            (app / "Contents/Info.plist").write_bytes(plistlib.dumps(info))
        support = patch.object(updater, "SUPPORT", root)
        support.start()
        self.addCleanup(support.stop)

    def installed(self):
        return updater.bundle_info(self.app)["CFBundleShortVersionString"]

    def test_install_preserves_running_or_stopped_service(self):
        for job in [None, "gui/501/test"]:
            with self.subTest(job=job), patch.object(updater, "loaded_service", return_value=job), \
                    patch.object(subprocess, "run") as run:
                updater.activate(self.app, self.staged, "1.2.0")
                self.assertEqual(self.installed(), "1.3.0")
                commands = [call.args[0] for call in run.call_args_list]
                restart = ["/bin/launchctl", "kickstart", "-k", job]
                self.assertEqual(commands, ([restart] if job else []) + [["/usr/bin/open", "-n", self.app]])
                updater.swap(self.staged, self.app)

    def test_failed_relaunch_restores_previous_app_and_service(self):
        with patch.object(updater, "loaded_service", return_value="test"), patch.object(subprocess, "run") as run:
            run.side_effect = [None, OSError("open failed"), None]
            with self.assertRaisesRegex(OSError, "open failed"):
                updater.activate(self.app, self.staged, "1.2.0")
            self.assertEqual(self.installed(), "1.2.0")
            self.assertEqual(run.call_args_list[0], run.call_args_list[-1])

    def test_busy_attendance_and_concurrent_upgrade_preserve_installed_app(self):
        with (updater.SUPPORT / "browser.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            with self.assertRaisesRegex(updater.UpdateError, "in progress"):
                updater.activate(self.app, self.staged, "1.2.0")
        with self.assertRaisesRegex(updater.UpdateError, "installed version changed"):
            updater.activate(self.app, self.staged, "1.1.0")
        self.assertEqual(self.installed(), "1.2.0")
