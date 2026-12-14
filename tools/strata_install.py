"""Install a pinned local or ModelScope Strata build with the target Studio interpreter."""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import sysconfig
import tempfile
import time
from urllib.parse import quote


MANIFEST = Path(__file__).with_name("strata_wheels.json")
LINUX_MANIFEST = Path(__file__).with_name("strata_wheels_linux.json")
PLATFORM = {"win-amd64": "win_amd64", "linux-x86_64": "linux_x86_64"}.get(sysconfig.get_platform())
BASE = "https://modelscope.cn/models/windecay/SimpAI_dev/resolve"
SEGMENT = 32 * 1024 * 1024


class InstallError(Exception):
    pass


def catalog(*, local_only=False):
    if not PLATFORM:
        raise InstallError("unsupported_platform")
    manifest = LINUX_MANIFEST if PLATFORM == "linux_x86_64" else MANIFEST
    try:
        data = json.loads(manifest.read_text(encoding="utf-8"))
        if PLATFORM == "linux_x86_64":
            if data.get("platform") != PLATFORM:
                raise InstallError("invalid_manifest")
            if data["revision"] is None and not local_only:
                raise InstallError("linux_pending")
        pending_local = PLATFORM == "linux_x86_64" and local_only and data["revision"] is None
        if ((not pending_local and not re.fullmatch(r"[0-9a-f]{40}", data["revision"]))
                or set(data["online"]) != {"cu129", "cu130"} or not isinstance(data["offline"], dict)):
            raise InstallError("invalid_manifest")
        for variant, item in data["online"].items():
            if (not re.fullmatch(r"\d+\.\d+\.\d+\+" + variant, item["version"])
                    or not re.fullmatch(r"[0-9a-f]{64}", item["sha256"])
                    or type(item["size"]) is not int or not 0 < item["size"] <= 4 * 1024**3):
                raise InstallError("invalid_manifest")
    except (OSError, KeyError, ValueError, TypeError, AttributeError):
        raise InstallError("invalid_manifest") from None
    return data


def filename(version):
    if not PLATFORM:
        raise InstallError("unsupported_platform")
    return f"simpai_strata-{version}-py3-none-{PLATFORM}.whl"


def _cache():
    if os.name == "nt":
        root = Path(os.environ.get("LOCALAPPDATA") or tempfile.gettempdir())
    else:
        root = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    return root / "SimpAI/Strata/downloads"


def fetch(session, url, path, total, notify, cancelled=None):
    """Resume an interrupted transfer; never append a response for a different range."""
    import requests

    offset = path.stat().st_size if path.exists() else 0
    if offset > total:
        path.unlink()
        offset = 0
    failures = 0
    deadline = time.monotonic() + 7200
    last = 0
    notify(stage="download", current=offset, total=total)
    while offset < total:
        if cancelled and cancelled():
            raise InstallError("download_cancelled")
        end = min(offset + SEGMENT, total) - 1
        headers = {"Range":f"bytes={offset}-{end}", "Accept-Encoding":"identity"}
        try:
            with session.get(url, stream=True, timeout=(12, 40), headers=headers) as reply:
                reply.raise_for_status()
                if reply.status_code == 206:
                    if reply.headers.get("Content-Range") != f"bytes {offset}-{end}/{total}":
                        raise InstallError("download_range")
                elif reply.status_code == 200:
                    # Some gateways ignore Range. Restart only on a complete response.
                    offset, end = 0, total - 1
                else:
                    raise InstallError("download_range")
                if (reply.headers.get("Content-Encoding", "identity") != "identity"
                        or reply.headers.get("Content-Length", str(end-offset+1)) != str(end-offset+1)):
                    raise InstallError("download_range")
                with path.open("ab" if offset else "wb") as out:
                    for chunk in reply.iter_content(256 * 1024):
                        if cancelled and cancelled():
                            raise InstallError("download_cancelled")
                        if time.monotonic() >= deadline:
                            raise InstallError("download_timeout")
                        if offset + len(chunk) > end + 1:
                            raise InstallError("download_range")
                        out.write(chunk)
                        offset += len(chunk)
                        now = time.monotonic()
                        if now - last >= 0.25 or offset == total:
                            notify(stage="download", current=offset, total=total)
                            last = now
                if offset != end + 1:
                    raise requests.ConnectionError("short response")
                failures = 0
        except requests.RequestException:
            failures += 1
            if failures >= 3 or time.monotonic() >= deadline:
                raise InstallError("download_failed") from None
            offset = path.stat().st_size if path.exists() else 0
            notify(stage="retry", current=offset, total=total)
            time.sleep(failures)


@contextmanager
def _file_lock(path, error, *, writing=True):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as lock:
        try:
            if os.name == "nt":
                import msvcrt
                # Readers lock a PID slot; replacement requires the entire range.
                lock.seek(0 if writing else os.getpid() % 0x7fffffff)
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 0x7fffffff if writing else 1)
            else:
                import fcntl
                mode = fcntl.LOCK_EX if writing else fcntl.LOCK_SH
                fcntl.flock(lock, mode | fcntl.LOCK_NB)
        except OSError:
            raise InstallError(error) from None
        yield


def _install_lock(cache):
    return _file_lock(cache / "install.lock", "install_busy")


def runtime_access(*, writing=False):
    key = hashlib.sha256(os.path.normcase(sys.prefix).encode()).hexdigest()[:20]
    return _file_lock(_cache() / f"runtime-{key}.lock", "runtime_busy", writing=writing)


def install(path, *, online_version=None, notify=None, approve=None, cancelled=None):
    data = catalog() if online_version else catalog(local_only=True)
    cache = _cache()
    with _install_lock(cache):
        return _install(data, cache, path, online_version, notify, approve, cancelled)


def _install(data, cache, path, online_version, notify, approve, cancelled):
    allowed = {**data["offline"], **{item["version"]:item["sha256"] for item in data["online"].values()}}
    if online_version:
        import requests
        item = next((row for row in data["online"].values() if row["version"] == online_version), None)
        if not item:
            raise InstallError("invalid_manifest")
        version = item["version"]
        cache.mkdir(parents=True, exist_ok=True)
        path = cache / (filename(version) + ".part")
        url = f"{BASE}/{data['revision']}/libs/strata/{quote(filename(version))}"
        with requests.Session() as session:
            fetch(session, url, path, item["size"], notify, cancelled)
        notify(stage="verify")
    else:
        version = next((v for v in allowed if path.name == filename(v)), None)
        if not version:
            raise InstallError("wrong_wheel")
    with tempfile.TemporaryDirectory(prefix="simpai-wheel-") as tmp:
        staged = Path(tmp) / filename(version)
        digest = hashlib.sha256()
        with path.open("rb") as src, staged.open("xb") as out:
            while block := src.read(1024 * 1024):
                if cancelled and cancelled():
                    raise InstallError("download_cancelled")
                digest.update(block)
                out.write(block)
        if not secrets.compare_digest(digest.hexdigest(), allowed[version]):
            if online_version:
                path.unlink(missing_ok=True)
            raise InstallError("checksum_failed")
        if approve and not approve():
            raise InstallError("download_cancelled")
        with runtime_access(writing=True):
            subprocess.run([sys.executable, "-I", "-m", "pip", "--isolated", "install", "--disable-pip-version-check",
                            "--no-index", "--no-deps", "--no-compile", "--force-reinstall", str(staged)],
                           check=True, timeout=300, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL)
            subprocess.run([sys.executable, "-I", "-B", "-c", "import sys, simpai_strata as s; "
                            "assert s.__version__ == sys.argv[1]", version],
                           check=True, timeout=30, stdin=subprocess.DEVNULL)
    if online_version:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass
    return version
