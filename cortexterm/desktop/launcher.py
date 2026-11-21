"""Launch the desktop checkout with this Python interpreter and the caller's workspace."""
import argparse
import os
from pathlib import Path
import subprocess
import sys


def main():
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf8", errors="replace")
    parser = argparse.ArgumentParser(description="CortexTerm 桌面版")
    parser.add_argument("--workspace", default=str(Path.cwd()))
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[2]
    desktop = root / "desktop"
    binary = desktop / "node_modules" / "electron" / "dist" / ("electron.exe" if os.name == "nt" else "electron")
    if sys.platform == "darwin":
        binary = desktop / "node_modules/electron/dist/Electron.app/Contents/MacOS/Electron"
    if not binary.is_file():
        raise SystemExit(f'请先安装桌面依赖：npm install --prefix "{desktop}"')
    env = {**os.environ, "CORTEXTERM_PYTHON": str(Path(sys.executable).with_name("python.exe")) if sys.executable.endswith("pythonw.exe") else sys.executable,
           "CORTEXTERM_WORKSPACE": str(Path(args.workspace).resolve())}
    env.pop("ELECTRON_RUN_AS_NODE", None)
    subprocess.Popen([str(binary), str(desktop)], cwd=str(root), env=env,
                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


if __name__ == "__main__":
    main()
