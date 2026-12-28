# SPDX-FileCopyrightText: 2026 Seek contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Downloads what the wishlist finds, one copy per wish, and holds it until somebody has decided.

This never searches by itself. Nicotine+ searches for the wishes at the pace the server allows,
and Seek looks at what comes back.
"""

import os
import sys
import time

from pynicotine.config import config
from pynicotine.core import core
from pynicotine.slskmessages import UserStatus
from pynicotine.utils import clean_file

import seek_downloads
import seek_links
import seek_rules
import seek_spectrum

FOLDER_NAME = "Seek - waiting for review"
BUSY = {"Queued", "Getting status", "Transferring"}
IGNORED = {"Filtered"}


class Wishes:

    TICK = 5                    # Seconds between looks at the downloads
    COLLECT = 30                # The first answer is rarely the best one
    MAX_COPIES = 500
    PATIENCE = 10 * 60          # Before giving up on a download that failed
    QUEUE_PATIENCE = 3 * 3600   # Before giving up on a queue that does not move

    def __init__(self, plugin):

        self.plugin = plugin
        data = plugin._load("wishes.json") or {}

        self.kinds = data.get("kinds", {})          # wish: what to get, if not the usual
        self.claims = data.get("claims", {})        # wish: the one copy being downloaded or reviewed
        self.rejected = data.get("rejected", {})    # wish: ids of copies nobody wants to see again

        self.choices = {}       # wish: other copies found
        self.deadlines = {}     # wish: when to stop collecting and choose
        self.failed = set()     # ids of copies that could not be downloaded, until Nicotine+ restarts
        self.seen = set()       # wishes whose download was on the list since Nicotine+ started
        self.progress = {}      # wish: (what the download looked like, since when)

    def save(self):
        self.plugin._save("wishes.json", {"kinds": self.kinds, "claims": self.claims, "rejected": self.rejected})

    # Wishes #

    @staticmethod
    def names():
        wishlist = getattr(core.search, "wishlist", None)      # Nicotine+ 3.4 and later
        return list(config.sections["server"]["autosearch"] if wishlist is None else wishlist)

    def is_on(self):
        # Without the tab there is nowhere to review anything
        return bool(self.plugin.settings["auto_download"] and self.plugin.ui is not None)

    def kind(self, wish):
        kind = self.kinds.get(wish, self.plugin.settings["wish_kind"])
        return kind if kind in seek_rules.KINDS else seek_rules.TRACK

    def set_kind(self, wish, kind):

        self.kinds[wish] = kind
        self.choices.pop(wish, None)
        self.deadlines.pop(wish, None)
        self.save()

    def add(self, wishes, kind):
        """Put new wishes on the Nicotine+ wishlist. Returns how many."""

        known = {seek_links._key(wish) for wish in self.names()}
        added = 0

        for wish in wishes:
            key = seek_links._key(wish) or wish

            if key in known:
                continue

            known.add(key)
            core.search.add_wish(wish)
            self.kinds[wish] = kind
            added += 1

        self.save()
        return added

    # Finding #

    @staticmethod
    def copy_id(username, source):
        return f"{username}\n{source}"

    def on_results(self, msg):

        if msg.token is None or not msg.list or not self.is_on():
            return

        search = core.search.searches.get(msg.token)

        if search is None or search.mode != "wishlist":
            return

        wish = search.term
        kind = self.kind(wish)

        if kind == seek_rules.NOTHING or (wish in self.claims and not self._is_stuck(wish)):
            return

        copies = seek_rules.find_copies(
            msg.username, [(path, size, attributes) for _code, path, size, _ext, attributes, *_rest in msg.list], kind,
            wanted=seek_rules.words(" ".join(search.included_words)),
            unwanted=seek_rules.words(" ".join(search.excluded_words)), partial="*" in wish,
            lossless_only=self.plugin.settings["lossless_only"], lowest_kbps=self.plugin.settings["lowest_bitrate"])

        if not copies:
            return

        if wish not in self.deadlines:
            self.deadlines[wish] = time.time() + self.COLLECT
            self.choices[wish] = []

        for copy in copies:
            copy.update(free=bool(msg.freeulslots), queue=msg.inqueue or 0, speed=msg.ulspeed or 0)

            if len(self.choices[wish]) < self.MAX_COPIES:
                self.choices[wish].append(copy)

    def _next_copy(self, wish):

        copies = seek_rules.best_first(self.choices.pop(wish, []), self.plugin.trust)
        transfers = core.downloads.transfers

        while copies:
            copy = copies.pop(0)
            copy_id = self.copy_id(copy["username"], copy["source"])

            if copy_id in self.failed or copy_id in self.rejected.get(wish, ()):
                continue

            if any(copy["username"] + path in transfers for path, _size, _attributes in copy["files"]):
                # Somebody is downloading this by hand already
                continue

            self.choices[wish] = copies
            return copy

        return None

    def _start(self, wish):

        copy = self._next_copy(wish)

        if copy is None:
            return

        if wish in self.claims:
            self._abandon(wish)

        username, source = copy["username"], copy["source"]
        # A folder of its own, so two wishes can never mix. Not everything in a wish can be in a file name.
        path = os.path.join(core.downloads.get_default_download_folder(username), FOLDER_NAME,
                            clean_file(wish[:80]).strip(" .") or "Wish")
        self.claims[wish] = {
            "username": username, "kind": copy["kind"], "source": source, "path": path,
            "files": {file_path: {"path": None, "state": "waiting"} for file_path, _size, _attributes in copy["files"]},
            "ready": False
        }
        self.progress.pop(wish, None)
        self.save()

        self.plugin.log('Found "%s" from %s', (wish, username))

        for file_path, size, attributes in copy["files"]:
            self._download(self.claims[wish], file_path, size, attributes)

        if copy["kind"] == seek_rules.RELEASE:
            # The search only showed what matched. The cover and the odd track may be missing.
            claim = self.claims[wish]

            def download(*file):
                if self.claims.get(wish) is claim and not claim["ready"]:
                    self._download(claim, *file)

            self.plugin.downloads.get_rest(username, source, copy["files"], download)

    @staticmethod
    def _download(claim, file_path, size, attributes):

        path = claim["path"]

        if claim["kind"] == seek_rules.RELEASE:
            path = core.downloads.get_folder_destination(claim["username"], claim["source"], download_folder_path=path)

        core.downloads.enqueue_download(claim["username"], file_path, folder_path=path, size=size,
                                        file_attributes=attributes)

    # Watching #

    def transfers(self, claim):
        """Virtual path and transfer for each file of a copy."""

        if claim["kind"] == seek_rules.RELEASE:
            for transfer in core.downloads.transfers.values():
                if (transfer.username == claim["username"] and transfer.status not in IGNORED
                        and transfer.virtual_path.rpartition("\\")[0] == claim["source"].rstrip("\\")):
                    claim["files"].setdefault(transfer.virtual_path, {"path": None, "state": "waiting"})

        found = {}

        for file_path in claim["files"]:
            transfer = core.downloads.transfers.get(claim["username"] + file_path)

            if transfer is not None and transfer.status not in IGNORED:
                found[file_path] = transfer

        return found

    def tick(self):

        now = time.time()

        for wish in [wish for wish, deadline in self.deadlines.items() if deadline <= now]:
            del self.deadlines[wish]

            if self.is_on() and wish in self.names() and (wish not in self.claims or self._is_stuck(wish)):
                self._start(wish)

        for wish in list(self.claims):
            self._look_at(wish)

    def has_file(self, username, file_path):
        return any(claim["username"] == username and file_path in claim["files"] for claim in self.claims.values())

    def on_finished(self, username, file_path, real_path):

        for claim in self.claims.values():
            if claim["username"] == username and file_path in claim["files"] and not claim["ready"]:
                claim["files"][file_path]["path"] = real_path
                self.save()

    def _look_at(self, wish):

        claim = self.claims[wish]
        files = claim["files"]
        transfers = {} if claim["ready"] else self.transfers(claim)

        if transfers:
            self.seen.add(wish)

        for file_path, transfer in transfers.items():
            if transfer.status == "Finished" and files[file_path]["path"] is None:
                # It was there already, or finished without this plugin running
                files[file_path]["path"] = core.downloads.get_current_download_file_path(transfer)
                self.save()

        self._check_files(claim)

        if claim["ready"]:
            return

        for file_path in list(files):
            # Taken off the download list before it was finished
            if files[file_path]["path"] is None and file_path not in transfers:
                del files[file_path]

        unfinished = [transfer for file_path, transfer in transfers.items() if files[file_path]["path"] is None]
        finished = [file for file in files.values() if file["path"] is not None]

        if not files:
            if wish in self.seen:
                self._reject_copy(wish)
            else:
                # Nicotine+ crashed before it saved its list, so nobody decided anything
                del self.claims[wish]
                self.save()

            self._start(wish)

        elif unfinished and not self._is_stuck(wish, unfinished):
            return

        elif finished:
            # A release with a file that never came is still worth showing
            for transfer in unfinished:
                del files[transfer.virtual_path]

            if unfinished:
                claim["incomplete"] = True
                core.downloads.clear_downloads(unfinished)

            if not any(self.plugin.key(claim["username"], file_path) in self.plugin.pending for file_path in files):
                claim["ready"] = True
                self.plugin.log('"%s" is ready for you to review in the Seek tab', wish)

                if self.plugin.ui is not None:
                    self.plugin.ui.highlight()

            self.save()

        elif self.choices.get(wish) and self.is_on():
            self._start(wish)

    def _check_files(self, claim):

        for file_path, file in claim["files"].items():
            key = self.plugin.key(claim["username"], file_path)

            if (file["path"] and file["state"] == "waiting" and seek_spectrum.is_audio(file["path"])
                    and key not in self.plugin.results and key not in self.plugin.failed):
                self.plugin.check(claim["username"], file_path, file["path"])

    def _is_stuck(self, wish, unfinished=None):

        claim = self.claims[wish]

        if claim["ready"]:
            return False

        if unfinished is None:
            unfinished = [transfer for transfer in self.transfers(claim).values() if transfer.status != "Finished"]

        now = time.time()
        look = (len(unfinished), sum((transfer.current_byte_offset or 0) for transfer in unfinished),
                sum((transfer.queue_position or 0) for transfer in unfinished))

        if (core.users.login_status == UserStatus.OFFLINE or wish not in self.progress
                or self.progress[wish][0] != look or any(transfer.status == "Paused" for transfer in unfinished)):
            self.progress[wish] = (look, now)
            return False

        patience = self.QUEUE_PATIENCE if any(transfer.status in BUSY for transfer in unfinished) else self.PATIENCE
        return now - self.progress[wish][1] >= patience

    def _abandon(self, wish):
        """Give up on a copy that will not come."""

        claim = self.claims.pop(wish)
        self.failed.add(self.copy_id(claim["username"], claim["source"]))
        core.downloads.clear_downloads(list(self.transfers(claim).values()))
        self.save()

    def _reject_copy(self, wish):

        claim = self.claims.pop(wish)
        self.rejected.setdefault(wish, []).append(self.copy_id(claim["username"], claim["source"]))
        self.save()

    def status(self, wish):
        """What is going on with a wish, and how far up the list it belongs."""

        claim = self.claims.get(wish)

        if claim is None:
            if self.kind(wish) == seek_rules.NOTHING or not self.is_on():
                return "Off", 4

            return ("Choosing a copy…", 2) if wish in self.deadlines else ("Waiting for a search", 3)

        if claim["ready"]:
            return ("Ready, but some files never came" if claim.get("incomplete") else "Ready for you"), 0

        transfers = [transfer for file_path, transfer in self.transfers(claim).items()
                     if claim["files"][file_path]["path"] is None]

        if not transfers:
            return "Checking the quality…", 1

        if any(transfer.status == "Transferring" for transfer in transfers):
            total = sum(transfer.size or 0 for transfer in transfers) or 1
            done = sum(transfer.current_byte_offset or 0 for transfer in transfers)
            left = f", {len(transfers)} files left" if len(transfers) > 1 else ""
            return f"Downloading {min(99, 100 * done // total)}%{left}", 1

        return f"Download: {transfers[0].status.lower()}", 1

    # Deciding #

    def audio(self, wish):
        """The files of a copy that need a decision."""

        return {file_path: file for file_path, file in self.claims[wish]["files"].items()
                if seek_spectrum.is_audio(file_path) and file["state"] == "waiting"}

    def decide(self, wish, keep, file_path=None):
        """Keep or reject one file, or all that are left. Returns what went wrong, if anything."""

        claim = self.claims.get(wish)

        if claim is None or not claim["ready"]:
            return None

        problem = None

        for path in ([file_path] if file_path else list(self.audio(wish))):
            problem = self._decide_file(claim, path, keep) or problem

        if not self.audio(wish):
            kept = any(file["state"] == "kept" for file in claim["files"].values())

            for path, file in list(claim["files"].items()):
                # The cover and such go wherever the music went
                if file["state"] == "waiting":
                    problem = self._decide_file(claim, path, kept) or problem

            self._remove_empty_folders(claim["path"])

            if kept:
                del self.claims[wish]
                self.choices.pop(wish, None)
                self.rejected.pop(wish, None)
                self.kinds.pop(wish, None)
                core.search.remove_wish(wish)
            else:
                self._reject_copy(wish)

                if self.is_on() and wish in self.names():
                    self._start(wish)

        self.save()
        return problem

    def _decide_file(self, claim, file_path, keep):

        file = claim["files"][file_path]
        path = file["path"]
        username = claim["username"]
        transfer = core.downloads.transfers.get(username + file_path)

        if os.path.isfile(path):
            try:
                if keep:
                    file["path"] = self._move(claim, path)
                else:
                    move_to_trash(path)

            except Exception as error:
                self.plugin.log("Could not move %s: %s", (path, error))
                return f"{os.path.basename(path)} could not be moved: {error}"

        file["state"] = "kept" if keep else "rejected"

        if keep:
            if transfer is not None:
                # So that opening it from the downloads list still works
                transfer.folder_path = os.path.dirname(file["path"])
        else:
            if transfer is not None:
                core.downloads.clear_downloads([transfer])

            self.plugin.uncount(username)

        return None

    def _move(self, claim, path):
        """Into the normal download folder, without ever replacing a file."""

        root = core.downloads.get_default_download_folder(claim["username"])
        folder = os.path.dirname(os.path.relpath(path, claim["path"]))

        if self.plugin.settings["organise"]:
            # By all of its files, also when they are kept one at a time
            folder = self.plugin.downloads.folder_for(
                [file["path"] for file in claim["files"].values() if file["path"]]) or folder

        return seek_downloads.move_into(os.path.join(root, folder), path)

    @staticmethod
    def _remove_empty_folders(path):

        for folder, _folders, _files in os.walk(path, topdown=False):
            try:
                os.rmdir(folder)
            except OSError:
                pass        # Something else is in there. Leave it.

        try:
            os.rmdir(os.path.dirname(path))
        except OSError:
            pass


def move_to_trash(path):
    """Raises an error, and leaves the file alone, if there is no trash to move it to."""

    from gi.repository import Gio, GLib

    try:
        Gio.File.new_for_path(path).trash(None)

    except GLib.Error as error:
        if sys.platform != "darwin" or not os.path.exists("/usr/bin/trash"):
            raise OSError(f"it could not be moved to the trash ({error.message})") from error

        import subprocess
        result = subprocess.run(["/usr/bin/trash", path], capture_output=True, text=True, timeout=30, check=False)

        if result.returncode:
            raise OSError(f"it could not be moved to the trash ({result.stderr.strip()})") from error
