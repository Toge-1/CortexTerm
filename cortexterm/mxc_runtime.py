"""Provision Microsoft's standalone Windows runner outside the project being run."""

from __future__ import annotations

import hashlib
import os
import platform
import tempfile
import threading
import urllib.request
import zlib
from functools import lru_cache
from pathlib import Path


VERSION = "1.2.0"
RELEASE = f"https://github.com/microsoft/mxc/releases/download/v{VERSION}/mxc-release-binaries.zip"
# Compressed ZIP member offsets, sizes and executable SHA-256 for this pinned
# release. Fetch only the architecture's runner, not the 545 MB all-platform ZIP.
_MEMBERS = {
    "amd64": ("x64", 511551404, 4632716, 13121848, "9c2b91cee2a44e11b0b34a625effdbdfc241352385f720f2b309309289425f81"),
    "arm64": ("arm64", 216070276, 2860181, 7584064, "e068714a4de7d7e1a865cad18b523641e4bd11d383e9bafdd5196b0a094987ac"),
}
_install_lock = threading.Lock()


def runtime_root() -> Path:
    return Path(os.environ["LOCALAPPDATA"]) / "CortexTerm" / "mxc"


def _download_member(start: int, size: int, unpacked_size: int, digest: str) -> bytes:
    compressed = bytearray()
    for offset in range(start, start + size, 1024 * 1024):
        end = min(offset + 1024 * 1024, start + size) - 1
        request = urllib.request.Request(RELEASE, headers={"Range": f"bytes={offset}-{end}"})
        for attempt in range(3):
            try:
                with urllib.request.urlopen(request, timeout=15) as response:
                    if response.status != 206 or not response.headers.get("Content-Range", "").startswith(f"bytes {offset}-{end}/"):
                        raise ValueError("release server did not return the requested ZIP range")
                    block = response.read(end - offset + 2)
                    if len(block) != end - offset + 1:
                        raise OSError("incomplete MXC download")
                compressed.extend(block)
                break
            except OSError:
                if attempt == 2:
                    raise
    inflater = zlib.decompressobj(-zlib.MAX_WBITS)
    data = inflater.decompress(compressed, unpacked_size + 1)
    if not inflater.eof or len(data) != unpacked_size or hashlib.sha256(data).hexdigest() != digest:
        raise ValueError("MXC executable did not match the pinned release")
    return data


@lru_cache(maxsize=1)
def executor() -> Path:
    member = _MEMBERS.get(platform.machine().lower())
    if member is None:
        raise RuntimeError(f"Windows MXC requires x64 or ARM64; this interpreter reports {platform.machine()}")
    arch, offset, size, unpacked, digest = member
    target = runtime_root() / VERSION / arch / "wxc-exec.exe"
    with _install_lock:
        if target.is_file() and hashlib.sha256(target.read_bytes()).hexdigest() == digest:
            return target
        try:
            data = _download_member(offset, size, unpacked, digest)
            target.parent.mkdir(parents=True, exist_ok=True)
            fd, name = tempfile.mkstemp(dir=target.parent)
            temporary = Path(name)
            try:
                with os.fdopen(fd, "wb") as handle:
                    handle.write(data)
                try:
                    os.replace(temporary, target)
                except PermissionError:
                    # Another CortexTerm may have installed and started the runner.
                    if not target.is_file() or hashlib.sha256(target.read_bytes()).hexdigest() != digest:
                        raise
            finally:
                temporary.unlink(missing_ok=True)
        except (OSError, ValueError, zlib.error) as exc:
            raise RuntimeError(
                f"Cannot install Microsoft MXC {VERSION}: {exc}. For offline use, copy "
                f"{arch}/wxc-exec.exe from {RELEASE} to {target}. No command was started."
            ) from exc
    return target
