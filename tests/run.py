# SPDX-License-Identifier: GPL-3.0-or-later
"""Run every test: python3 tests/run.py /path/to/nicotine-plus"""
import os
import pathlib
import subprocess
import sys

environment = {**os.environ, "PYTHONPATH": os.path.abspath(sys.argv[1]) if len(sys.argv) > 1 else "",
               "PYTHONUTF8": "1", "PYTHONDONTWRITEBYTECODE": "1"}
failed = []

for path in sorted(pathlib.Path(__file__).parent.glob("test_*.py")):
    print(f"\n{path.name}", flush=True)

    # One process each, because Nicotine+ keeps a lot in global variables
    if subprocess.run([sys.executable, str(path)], env=environment, check=False).returncode:
        failed.append(path.name)

sys.exit(f"Failed: {', '.join(failed)}" if failed else 0)
