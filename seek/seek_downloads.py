# SPDX-FileCopyrightText: 2026 Seek contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Keeps an eye on every download: who delivers, what is stuck, and where it goes in the end."""

import os
import re
import shutil
import time

from pynicotine import slskmessages
from pynicotine.core import core
from pynicotine.events import events
from pynicotine.slskmessages import FolderContentsRequest
from pynicotine.slskmessages import UserStatus
from pynicotine.slskmessages import initial_token

import seek_rules
import seek_spectrum
import seek_tags

MOVING = "Transferring"
WAITING = {"Queued", "Getting status"}
# Reasons that say something about the other person. Logging off is not one: they may be back tomorrow.
BROKEN_PROMISES = {"Cancelled", "Connection closed", "Connection timeout", "File read error.", "File not shared.",
                   "Banned", "Disallowed extension"}


def set_folder(transfer, folder):
    """Point a finished download at where its file went, so that opening it from the list still works.

    Nicotine+ 3.3.10 finds the row of a download by this folder, and crashes on clearing it when the folder
    has changed in the meantime. So the row goes first, and comes back under the new folder.
    """

    events.emit("clear-download", transfer)
    transfer.folder_path = folder
    transfer.iterator = 0       # No row yet, but not new either, so the Downloads tab is not highlighted
    events.emit("update-download", transfer)


def move_into(folder, path):
    """Move a file without ever replacing one. Returns where it ended up."""

    name, extension = os.path.splitext(os.path.basename(path))
    target = os.path.join(folder, name + extension)
    number = 1

    while os.path.lexists(target):
        target = os.path.join(folder, f"{name} ({number}){extension}")
        number += 1

    os.makedirs(folder, exist_ok=True)
    shutil.move(path, target)
    return target


class Downloads:

    STUCK = 60                  # Seconds without a single byte, before saying so
    STUCK_IN_QUEUE = 3600       # Seconds without moving up. Queues are slow, so this is long.
    MAX_FAILURES = 500          # Per user
    PATIENCE = 3600             # Seconds to wait for the rest of a folder before sorting it

    def __init__(self, plugin):

        self.plugin = plugin
        self.failures = plugin._load("failures.json") or {}     # username: files that never came
        self.moves = {}         # download: (what it looked like, since when)
        self.folders = {}       # Folders asked for, (username, folder): [(paths the search showed, what to do)]
        self.arrived = {}       # Finished but not sorted yet, (username, folder): [since when, {virtual path: path}]

    # Who delivers #

    def on_abort(self, transfer, status, *_args):

        if status not in BROKEN_PROMISES or core.users.login_status == UserStatus.OFFLINE:
            return

        # By file, because Nicotine+ tries the same one again and again
        files = self.failures.setdefault(transfer.username, [])

        if transfer.virtual_path not in files:
            files.append(transfer.virtual_path)
            del files[:-self.MAX_FAILURES]
            self.plugin._save("failures.json", self.failures)

    def on_finished(self, username, virtual_path, path):

        if self.plugin.settings["organise"] and not self.plugin.wishes.has_file(username, virtual_path):
            group = self.arrived.setdefault((username, virtual_path.rpartition("\\")[0]), [0, {}])
            group[0] = time.time()
            group[1][virtual_path] = path

        files = self.failures.get(username, [])

        if virtual_path in files:
            files.remove(virtual_path)

            if not files:
                del self.failures[username]

            self.plugin._save("failures.json", self.failures)

    # What is stuck #

    def tick(self):

        now = time.time()
        moves = {}
        limit = self.plugin.settings["give_up_minutes"] * 60
        given_up = []

        if core.users.login_status != UserStatus.OFFLINE:
            for key, transfer in core.downloads.transfers.items():
                if transfer.status != MOVING and transfer.status not in WAITING:
                    continue

                look = (transfer.status, transfer.current_byte_offset, transfer.queue_position)
                before = self.moves.get(key)
                moves[key] = before if before is not None and before[0] == look else (look, now)

                if limit and transfer.status == MOVING and now - moves[key][1] >= max(limit, self.STUCK):
                    given_up.append(transfer)

        self.moves = moves
        self._sort_arrived(now)

        if given_up:
            # Nicotine+ asks again by itself after this, on a new connection
            core.downloads.abort_downloads(given_up, status="Connection timeout")

            for transfer in given_up:
                self.moves.pop(transfer.username + transfer.virtual_path, None)
                self.plugin.log("Gave up on %s from %s: nothing came for %s minutes",
                                (transfer.virtual_path.rpartition("\\")[2], transfer.username, limit // 60))

    def stuck_for(self, transfer):
        """Words for how long a download has not moved, or None if it is fine."""

        move = self.moves.get(transfer.username + transfer.virtual_path)

        if move is None or move[0][0] != transfer.status or move[0][1] != transfer.current_byte_offset:
            return None

        seconds = time.time() - move[1]

        if seconds < (self.STUCK if transfer.status == MOVING else self.STUCK_IN_QUEUE):
            return None

        minutes = int(seconds // 60)
        hours = minutes // 60
        text = f"{minutes} min" if minutes < 60 else f"{hours} h" if hours < 48 else f"{hours // 24} days"
        return f"Stuck for {text}" if transfer.status == MOVING else f"Queue stuck for {text}"

    # Whole folders #

    def get_folder(self, username, folder, files):
        """Download a release somebody found by searching. The search only showed the files that matched."""

        destination = core.downloads.get_folder_destination(username, folder)

        def download(path, size, attributes):
            core.downloads.enqueue_download(username, path, folder_path=destination, size=size,
                                            file_attributes=attributes)

        for file in files:
            download(*file)

        self.get_rest(username, folder, files, download)

    def get_rest(self, username, folder, files, download):
        """Ask for the cover and whatever else belongs to a release, and call download for each file."""

        self.folders.setdefault((username, folder), []).append(([path for path, *_rest in files], download))

        if hasattr(core.downloads, "request_folder"):       # Nicotine+ 3.4 and later
            core.downloads.request_folder(username, folder)
            return

        # Nicotine+ 3.3 has something for this too, but it downloads whatever else is in the folder
        # ponytail: asks once. Without an answer the cover is missing, but no music the search showed.
        if hasattr(slskmessages, "AddAllowedResponse"):     # 3.3.11 only reads what it expects
            core.send_message_to_network_thread(
                slskmessages.AddAllowedResponse(slskmessages.FolderContentsResponse, username + folder))

        core.send_message_to_peer(username, FolderContentsRequest(folder, initial_token()))

    def on_folder(self, msg):

        if not msg.list:
            return      # Nicotine+ 3.4 asks again in another way

        # Not msg.dir: 3.3.11 clears that when Nicotine+ itself did not ask
        for folder, contents in msg.list.items():
            files = [(folder.rstrip("\\") + "\\" + name, size, attributes)
                     for _code, name, size, _ext, attributes, *_rest in contents]

            for shown, download in self.folders.pop((msg.username, folder), ()):
                rest = seek_rules.rest_of_release(files, shown)

                if files and not rest:
                    self.plugin.log("%s has %s files in it, so Seek only downloads the %s it showed", (
                        folder.rpartition("\\")[2], len(files), len(shown)))

                for file in rest:
                    download(*file)

    # Sorting #

    def _sort_arrived(self, now):

        transfers = core.downloads.transfers

        for (username, folder), (since, files) in list(self.arrived.items()):
            if any(self.plugin.key(username, path) in self.plugin.pending for path in files):
                continue        # Being checked where it is

            if now - since < self.PATIENCE and any(
                    transfer.username == username and transfer.virtual_path.rpartition("\\")[0] == folder
                    and transfer.status not in {"Finished", "Filtered", "Paused"} for transfer in transfers.values()):
                continue        # A release is easier to recognize in one piece

            del self.arrived[username, folder]
            moved, problem = self.sort({path: transfers.get(username + virtual_path)
                                        for virtual_path, path in files.items()})

            if problem:
                self.plugin.log("Did not sort %s: %s", (folder.rpartition("\\")[2], problem))
            elif moved:
                self.plugin.log("Sorted %s into %s", (folder.rpartition("\\")[2],
                                                      os.path.dirname(next(iter(moved.values())))))

    @staticmethod
    def folder_for(paths):
        """Where the tags of these files say they belong, inside the download folder. None if they do not say."""

        tags = []

        for path in paths:
            if seek_spectrum.is_audio(path):
                try:
                    tags.append(seek_tags.read(path))
                except seek_tags.TagError:
                    pass

        return seek_tags.folder_for(tags)

    def sort(self, transfers, extras=()):
        """Move files into Artist/Year - Album. transfers: {path: transfer or None}

        Returns ({old path: new path}, what went wrong)
        """

        paths = [path for path in (*transfers, *extras) if os.path.isfile(path)]
        username = next((transfer.username for transfer in transfers.values() if transfer is not None), None)
        root = os.path.abspath(core.downloads.get_default_download_folder(username))

        if not paths or not all(os.path.abspath(path).startswith(root + os.sep) for path in paths):
            return {}, "The files are not in your download folder, so they stay where they are"

        folder = self.folder_for(paths)

        if folder is None:
            return {}, "The files stay where they are, because their tags have no artist or album"

        moved = {}

        for path in paths:
            current = os.path.dirname(path)
            target = os.path.join(root, folder)
            disc = re.fullmatch(r"(?:cd|disc|disk)[\s_-]*\d+", os.path.basename(current), re.I)

            if disc:
                target = os.path.join(target, disc.group())

            if os.path.normcase(os.path.abspath(current)) == os.path.normcase(target):
                continue

            try:
                moved[path] = move_into(target, path)
            except OSError as error:
                return moved, f"{os.path.basename(path)} could not be moved ({error})"

            if transfers.get(path) is not None:
                set_folder(transfers[path], target)

        for current in {os.path.dirname(path) for path in moved}:
            while os.path.abspath(current) != root:
                try:
                    os.rmdir(current)
                except OSError:
                    break       # Something else is in there. Leave it.

                current = os.path.dirname(current)

        return moved, None
