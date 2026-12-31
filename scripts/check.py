"""Run against a throwaway home, even on a machine with a live daemon."""

import os
from pathlib import Path
import subprocess
import sys
import tempfile

root = Path(__file__).resolve().parents[1]
with tempfile.TemporaryDirectory() as home:
    env = {k: v for k, v in os.environ.items() if not k.startswith("OPENASSISTANT_")}
    env.update(
        HOME=home,
        PYTHONPATH=str(root / "src"),
        XDG_RUNTIME_DIR=home + "/run",
        XDG_DATA_HOME=home + "/data",
        XDG_CONFIG_HOME=home + "/config",
        XDG_STATE_HOME=home + "/state",
        TMPDIR=home,
        HYPRLAND_INSTANCE_SIGNATURE="",
        WAYLAND_DISPLAY="",
        XDG_DATA_DIRS=home,
    )
    sys.exit(
        subprocess.call(
            [sys.executable, "-B", "-m", "unittest", "discover", "-s", "tests", *sys.argv[1:]],
            cwd=root,
            env=env,
        )
    )
