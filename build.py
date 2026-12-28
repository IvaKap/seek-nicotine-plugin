# SPDX-License-Identifier: GPL-3.0-or-later
"""Build the zip people download: python3 build.py"""
import pathlib
import re
import zipfile

root = pathlib.Path(__file__).parent
version = re.search(r'Version = "(.+)"', (root / "seek/PLUGININFO").read_text(encoding="utf-8")).group(1)
target = root / "dist" / f"seek-{version}.zip"
target.parent.mkdir(exist_ok=True)

with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
    for path in sorted((root / "seek").rglob("*")):
        if path.suffix == ".py" or path.name in {"PLUGININFO", "LICENSE", "COPYING"}:
            archive.write(path, path.relative_to(root))

    archive.write(root / "README.md", "seek/README.md")

print(target)
