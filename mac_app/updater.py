"""Install stable releases from the app's private GitHub repository (macOS)."""

import ctypes
import fcntl
import hashlib
import json
import os
import platform
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = "Crebain-Intelligence/propertime-wifi"
BUNDLE_ID = "com.local.ProperTimeWiFi"
SUPPORT = Path.home() / "Library/Application Support/ProperTimeWiFi"
SERVICE = "com.local.propertime-wifi"


class UpdateError(Exception):
    pass


class RecoveryError(UpdateError):
    """The prior bundle must be kept for manual recovery."""


def version(value):
    if not re.fullmatch(r"(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)", value, re.ASCII):
        raise UpdateError(f"Unsupported release version: {value}")
    return tuple(map(int, value.split(".")))


def gh(*args):
    search = ["/opt/homebrew/bin", "/usr/local/bin", str(Path.home() / ".local/bin")]
    executable = shutil.which("gh", path=os.pathsep.join(search) + ":" + os.getenv("PATH", ""))
    if not executable:
        raise UpdateError("Install GitHub CLI (gh), then run ‘gh auth login --hostname github.com’ in Terminal.")
    env = dict(os.environ, GH_HOST="github.com", GH_PROMPT_DISABLED="1", GH_NO_UPDATE_NOTIFIER="1")
    result = subprocess.run([executable, *args], env=env, stdin=subprocess.DEVNULL,
                            capture_output=True, text=True, timeout=300)
    if result.returncode:
        raise UpdateError("Could not read the private GitHub release. Check your network and run "
                          "‘gh auth status --hostname github.com’ with an account that can access " + REPO + ".")
    return result.stdout


def latest_release():
    release = json.loads(gh("api", "--hostname", "github.com", f"repos/{REPO}/releases/latest"))
    tag = release["tag_name"]
    if release["draft"] or release["prerelease"] or not tag.startswith("v"):
        raise UpdateError("GitHub did not return a stable release.")
    number = tag[1:]
    version(number)
    name = f"ProperTime-WiFi-{number}.zip"
    assets = [a for a in release["assets"] if a["name"] == name and a["state"] == "uploaded"]
    if len(assets) != 1 or not re.fullmatch(r"sha256:[a-f0-9]{64}", assets[0].get("digest") or ""):
        raise UpdateError(f"Release {tag} is missing its verified Mac archive.")
    return number, name, assets[0]["digest"]


def bundle_info(app):
    with (app / "Contents/Info.plist").open("rb") as handle:
        info = plistlib.load(handle)
    if info["CFBundleIdentifier"] != BUNDLE_ID:
        raise UpdateError("The app’s bundle identifier does not match ProperTime Wi-Fi.")
    return info


def stage_release(work, release):
    number, name, digest = release
    archive = work / name
    gh("release", "download", f"v{number}", "--repo", f"github.com/{REPO}",
       "--pattern", name, "--output", str(archive))
    checksum = hashlib.sha256()
    with archive.open("rb") as file:
        for block in iter(lambda: file.read(1024 * 1024), b""):
            checksum.update(block)
    if f"sha256:{checksum.hexdigest()}" != digest:
        raise UpdateError("The downloaded archive failed its SHA-256 check. Try again.")
    subprocess.run(["/usr/bin/ditto", "-x", "-k", archive, work], check=True)
    staged = work / "ProperTime Wi-Fi.app"
    info = bundle_info(staged)
    if info["CFBundleShortVersionString"] != number:
        raise UpdateError("The app version does not match the release.")
    subprocess.run(["/usr/bin/codesign", "--verify", "--deep", "--strict", staged], check=True)
    minimum = tuple(map(int, info["LSMinimumSystemVersion"].split(".")))
    if tuple(map(int, platform.mac_ver()[0].split("."))) < minimum:
        raise UpdateError(f"This release requires macOS {info['LSMinimumSystemVersion']} or newer.")
    executable = staged / "Contents/MacOS" / info["CFBundleExecutable"]
    if subprocess.run(["/usr/bin/lipo", executable, "-verify_arch", platform.machine()]).returncode:
        raise UpdateError("This release does not support this Mac’s processor.")
    return staged


def prepare_browser(app, staged):
    vendor = Path("Contents/Resources/engine/vendor")
    browsers = vendor / "playwright/driver/package/browsers.json"
    if (staged / browsers).read_bytes() != (app / browsers).read_bytes():
        # Keep the current version's browser available if installation fails.
        env = dict(os.environ, PYTHONPATH=str(staged / vendor), PYTHONDONTWRITEBYTECODE="1",
                   PLAYWRIGHT_SKIP_BROWSER_GC="1")
        subprocess.run(["/usr/bin/python3", "-m", "playwright", "install", "chromium"],
                       env=env, cwd=staged, check=True, timeout=600, stdout=subprocess.DEVNULL)


def swap(left, right):
    # Both directories are on the same volume. macOS exchanges them atomically.
    libc = ctypes.CDLL("/usr/lib/libSystem.B.dylib", use_errno=True)
    if libc.renamex_np(os.fsencode(left), os.fsencode(right), 0x00000002):  # RENAME_SWAP
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error), str(right))


def loaded_service(app):
    plist = Path.home() / "Library/LaunchAgents" / f"{SERVICE}.plist"
    if not plist.exists():
        return None
    with plist.open("rb") as handle:
        directory = plistlib.load(handle).get("WorkingDirectory")
    if directory != str(app / "Contents/Resources/engine"):
        return None
    job = f"gui/{os.getuid()}/{SERVICE}"
    if subprocess.run(["/bin/launchctl", "print", job], capture_output=True).returncode == 0:
        return job
    return None


def activate(app, staged, current):
    # The service holds this same lock throughout a reporting transaction.
    with (SUPPORT / "browser.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise UpdateError("Attendance reporting or sign-in is in progress. Try the update again when it finishes.")
        if bundle_info(app)["CFBundleShortVersionString"] != current:
            raise UpdateError("The installed version changed. Reopen the app and check again.")
        job = loaded_service(app)
        swap(staged, app)
        try:
            if job:
                subprocess.run(["/bin/launchctl", "kickstart", "-k", job], check=True)
            subprocess.run(["/usr/bin/open", "-n", app], check=True)
        except Exception:
            try:
                swap(staged, app)
            except OSError as error:
                raise RecoveryError(f"Could not restore the previous app. Its backup is at {staged}.") from error
            if job:
                subprocess.run(["/bin/launchctl", "kickstart", "-k", job], check=True)
            raise


def main(args):
    command, app_path, current, *confirmed = args
    app = Path(app_path)
    release = latest_release()
    number = release[0]
    newer = version(number) > version(current)
    if command == "check":
        if newer:
            print(number)
        return
    if command != "install" or confirmed != [number] or not newer:
        raise UpdateError("The available release changed. Check for updates again.")
    try:
        work = Path(tempfile.mkdtemp(prefix=".propertime-update-", dir=app.parent))
    except PermissionError:
        raise UpdateError("Move the app to a writable Applications folder, then reopen it and try again.")
    try:
        staged = stage_release(work, release)
        prepare_browser(app, staged)
        activate(app, staged, current)
    except RecoveryError:
        raise
    except BaseException:
        shutil.rmtree(work, ignore_errors=True)
        raise
    shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except (UpdateError, OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        sys.exit(str(exc))
