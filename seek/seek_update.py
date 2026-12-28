# SPDX-FileCopyrightText: 2026 Seek contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Find new versions of Seek on GitHub and put them in place. Knows nothing about Nicotine+."""

import hashlib
import io
import os
import re
import shutil
import zipfile

import seek_links

REPOSITORY = "IvaKap/seek-nicotine-plugin"
RELEASES = f"https://github.com/{REPOSITORY}/releases"
TIMEOUT = 30


class UpdateError(Exception):
    """The message is for the user."""


def number(version):
    """0.10.0 is newer than 0.9.1"""
    return tuple(map(int, re.findall(r"\d+", version)))


def version_in(text):
    """The version in the text of a PLUGININFO file."""
    found = re.search(r'^Version\s*=\s*"([\d.]+)"', text, re.M)
    return found.group(1) if found else "0"


def current_version(folder):
    with open(os.path.join(folder, "PLUGININFO"), encoding="utf-8") as handle:
        return version_in(handle.read())


def find(current):
    """{"version", "url", "sha256"} of the newest version, or None if that is the current one."""

    # A list, because the address for the latest one leaves out test versions
    releases = seek_links._fetch_json(f"https://api.github.com/repos/{REPOSITORY}/releases?per_page=20",
                                      timeout=TIMEOUT, kind=list)
    found = []

    for release in releases:
        version = re.fullmatch(r"v(\d+(?:\.\d+)+)", str(release.get("tag_name")))

        if not version or release.get("draft") or number(version.group(1)) <= number(current):
            continue

        for file in release.get("assets") or []:
            url, digest = str(file.get("browser_download_url")), str(file.get("digest"))

            if (url == f"{RELEASES}/download/{version.group()}/seek-{version.group(1)}.zip"
                    and re.fullmatch(r"sha256:[0-9a-f]{64}", digest)):
                found.append({"version": version.group(1), "url": url, "sha256": digest[7:]})

    return max(found, key=lambda update: number(update["version"]), default=None)


def install(update, folder, workspace):
    """Replace the plugin in this folder. The version before it stays in the workspace."""

    if os.path.islink(folder) or os.path.exists(os.path.join(os.path.dirname(os.path.realpath(folder)), ".git")):
        raise UpdateError("this copy of Seek belongs to a Git repository, so update it there")

    data = seek_links._fetch_bytes(update["url"], timeout=TIMEOUT)

    if hashlib.sha256(data).hexdigest() != update["sha256"]:
        raise UpdateError("the download is damaged. Try again later")

    new, previous = os.path.join(workspace, "new"), os.path.join(workspace, "previous")
    shutil.rmtree(new, ignore_errors=True)

    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            names = archive.namelist()

            if (not all(name.startswith("seek/") and ".." not in name.split("/") for name in names)
                    or "seek/__init__.py" not in names
                    or version_in(archive.read("seek/PLUGININFO").decode("utf-8")) != update["version"]):
                raise UpdateError("the download is not what it should be. Please report this")

            archive.extractall(new)

        shutil.rmtree(previous, ignore_errors=True)
        os.rename(folder, previous)

        try:
            os.rename(os.path.join(new, "seek"), folder)
        except OSError:
            os.rename(previous, folder)
            raise

    except (OSError, KeyError, zipfile.BadZipFile) as error:
        raise UpdateError(f"the new version could not be put in place ({error})") from error

    finally:
        shutil.rmtree(new, ignore_errors=True)
