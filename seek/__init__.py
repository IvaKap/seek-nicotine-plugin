# SPDX-FileCopyrightText: 2026 Seek contributors
# SPDX-License-Identifier: GPL-3.0-or-later

import hashlib
import json
import os
import queue
import threading
import time
import traceback

import seek_downloads
import seek_google
import seek_links
import seek_rules
import seek_spectrum
import seek_update
import seek_wishes

from pynicotine.config import config
from pynicotine.core import core
from pynicotine.events import events
from pynicotine.pluginsystem import BasePlugin


class Plugin(BasePlugin):

    MAX_RESULTS = 500

    def __init__(self, *args, **kwargs):

        super().__init__(*args, **kwargs)

        self.settings = {
            "auto_download": False,
            "wish_kind": seek_rules.TRACK,
            "lossless_only": False,
            "lowest_bitrate": 320,
            "show_picks": True,
            "flag_fakes": True,
            "check_downloads": True,
            "compact_downloads": True,
            "give_up_minutes": 10,
            "organise": False,
            "resolve_links": True,
            "show_user_counts": True,
            "check_updates": True,
            "music_folder": "",
            "discogs_token": "",
            "youtube_key": "",
            "google_client_id": "",
            "google_client_secret": ""
        }
        self.metasettings = {
            "compact_downloads": {
                "description": "New compact view in the Downloads tab (switch it off for the old Nicotine+ view)",
                "type": "bool"
            },
            "auto_download": {
                "description": "Download what your wishlist finds, and hold it in the Seek tab until you have decided",
                "type": "bool"
            },
            "wish_kind": {
                "description": "What to get for each wish (you can change it for single wishes in the Seek tab)",
                "type": "dropdown",
                "options": seek_rules.KINDS
            },
            "lossless_only": {
                "description": "Only download lossless files, such as FLAC and WAV",
                "type": "bool"
            },
            "lowest_bitrate": {
                "description": "Lowest bitrate in kbps for MP3 and the like (0 accepts everything)",
                "type": "int", "minimum": 0, "maximum": 320, "stepsize": 32
            },
            "show_picks": {
                "description": "Show the best picks above your search results",
                "type": "bool"
            },
            "flag_fakes": {
                "description": "Mark search results that are too small for the quality they claim (⚠)",
                "type": "bool"
            },
            "check_downloads": {
                "description": "Check the quality of music when it finishes downloading",
                "type": "bool"
            },
            "give_up_minutes": {
                "description": "Give up on a download when nothing arrives for this many minutes, "
                               "so that Nicotine+ can try again (0 never gives up)",
                "type": "int", "minimum": 0, "maximum": 240, "stepsize": 5
            },
            "organise": {
                "description": "Sort finished music into Artist/Year - Album folders, going by the tags in the files",
                "type": "bool"
            },
            "resolve_links": {
                "description": "Turn YouTube, Bandcamp and Discogs links into searches",
                "type": "bool"
            },
            "show_user_counts": {
                "description": "Show how many downloads worked next to each user (for example: name ↓9 of 19)",
                "type": "bool"
            },
            "check_updates": {
                "description": "Ask GitHub once a day whether there is a new version of Seek",
                "type": "bool"
            },
            "music_folder": {
                "description": "Your music, to see in Catalogues what you have (besides your downloads and shares)",
                "type": "file", "chooser": "folder"
            },
            "discogs_token": {
                "description": "Discogs token (free, needed for wantlists and Discogs catalogues)",
                "type": "string"
            },
            "youtube_key": {
                "description": "YouTube API key (free, needed to import more than 15 videos of a playlist)",
                "type": "string"
            },
            "google_client_id": {
                "description": "Google client ID (free, needed for your private YouTube playlists)",
                "type": "string"
            },
            "google_client_secret": {
                "description": "Google client secret (Google shows it together with the client ID)",
                "type": "string"
            }
        }

        self.folder = os.path.join(config.data_folder_path, "seek")
        self.google = seek_google.Google(os.path.join(self.folder, "youtube.json"))
        self.counts = {}        # username: number of finished downloads
        self.results = {}       # "username\nvirtual path": finding, oldest first
        self.failed = {}        # the same keys: why the check failed, for this session only
        self.pending = set()
        self.jobs = queue.Queue()
        self.ui = None
        self.wishes = None
        self.downloads = seek_downloads.Downloads(self)
        self.version = seek_update.current_version(os.path.dirname(os.path.abspath(__file__)))
        self.update = {}        # when somebody last looked, and the new version if there is one
        self.views = {}         # name: filters, grouping and hidden columns of a search tab
        self.timer = None
        self.listeners = []
        self.reported = set()

    # Starting and stopping #

    def loaded_notification(self):

        self.results = self._load("results.json") or {}
        self.views = self._load("views.json") or {}
        self.update = self._load("update.json") or {}
        self.counts = self._load("users.json")

        if self.counts is None:
            self.counts = self._count_earlier_downloads()
            self._save("users.json", self.counts)

        threading.Thread(target=self._work, name="SeekSpectrum", args=(self.jobs,), daemon=True).start()

        self.wishes = seek_wishes.Wishes(self)
        self.listeners = [("file-search-response", self.safely(self.wishes.on_results)),
                          ("folder-contents-response", self.safely(self.downloads.on_folder)),
                          ("abort-download", self.safely(self.downloads.on_abort))]

        for name, function in self.listeners:
            events.connect(name, function)

        # The window does not exist yet when Nicotine+ is starting
        events.schedule(delay=1, callback=self.safely(self._attach_ui))
        self.timer = events.schedule(delay=self.wishes.TICK, callback=self.safely(self._tick), repeat=True)

    def disable(self):

        self.jobs.put(None)
        self.google.cancel()

        if self.timer is not None:
            events.cancel_scheduled(self.timer)
            self.timer = None

        for name, function in self.listeners:
            try:
                events.disconnect(name, function)
            except ValueError:
                pass        # Nicotine+ is quitting and has let go of everything already

        self.listeners = []

        if self.ui is not None:
            self.ui.detach()
            self.ui = None

    def safely(self, function):
        """Nicotine+ quits when an error reaches it from a timer or a click. Put it in the log instead."""

        def call(*args):
            try:
                return function(*args)

            except Exception as error:
                problem = f"{function.__name__}: {type(error).__name__}: {error}"

                if problem not in self.reported:    # Some of these run for every row on the screen
                    self.reported.add(problem)
                    self.log("Something went wrong in %s\n%s", (problem, traceback.format_exc()))

                return None

        return call

    def in_background(self, function, done):
        """Run something slow, then call done(result, error) in the main thread."""

        def work():
            result = problem = None

            try:
                result = function()
            except Exception as error:
                problem = error

            events.invoke_main_thread(self.safely(done), result, problem)

        threading.Thread(target=work, name="SeekBackground", daemon=True).start()

    def _tick(self):

        self.wishes.tick()
        self.downloads.tick()
        self._look_for_update()

        if self.ui is not None:
            self.ui.refresh_wishes()
            self.ui.redraw_downloads()

    def _attach_ui(self):

        try:
            import seek_ui
            self.ui = seek_ui.attach(self)

            if self.ui is not None:
                self.ui.refresh()       # The tab was drawn before it was known to be there

        except Exception as error:
            # Nicotine+ has no official way for plugins to add to its window, so an update can break this.
            # Everything else keeps working, and findings still appear in the log.
            self.log("Could not add to the Nicotine+ window. Findings will only appear in the log. (%s: %s)",
                     (type(error).__name__, error))

    # Files #

    def _load(self, name):
        """The saved data, or None if there is none that can be read."""

        path = os.path.join(self.folder, name)

        try:
            with open(path, encoding="utf-8") as handle:
                data = json.load(handle)

            if isinstance(data, dict):
                return data

        except FileNotFoundError:
            return None

        except (OSError, ValueError) as error:
            self.log("Could not read %s: %s", (path, error))

        try:
            # Keep what is there. It is about to be replaced.
            os.replace(path, path + ".damaged")
        except OSError:
            pass

        return None

    def _save(self, name, data):

        path = os.path.join(self.folder, name)

        try:
            os.makedirs(self.folder, exist_ok=True)

            with open(path + ".new", "w", encoding="utf-8") as handle:
                json.dump(data, handle, ensure_ascii=False)

            os.replace(path + ".new", path)

        except OSError as error:
            self.log("Could not save %s: %s", (path, error))

    # New versions #

    def new_version(self):
        """What there is to know about a newer version, or None"""

        found = self.update.get("found")
        is_newer = found and seek_update.number(found["version"]) > seek_update.number(self.version)
        return found if is_newer and self.settings["check_updates"] else None

    def _look_for_update(self):

        if not self.settings["check_updates"] or 0 <= time.time() - self.update.get("checked", 0) < 24 * 3600:
            return

        self.update["checked"] = time.time()

        def answer(found, error):
            if error is None:       # Otherwise try again tomorrow
                self.update["found"] = found

            self._save("update.json", self.update)

            if self.ui is not None:
                self.ui.refresh()

        self.in_background(lambda: seek_update.find(self.version), answer)

    def install_update(self, done):
        """Replace this plugin by the new version, and start that. Calls done(error) if it does not work."""

        found = self.new_version()
        folder = os.path.dirname(os.path.abspath(__file__))

        def answer(_result, error):

            if error is not None:
                done(error)
                return

            self.update["installed"] = found["version"]
            self._save("update.json", self.update)
            core.pluginhandler.reload_plugin(os.path.basename(folder))

        self.in_background(lambda: seek_update.install(found, folder, os.path.join(self.folder, "update")), answer)

    # Links #

    def look_up_link(self, text, done):
        """Find the search for a link in the background, then call done(text, query) in the main thread."""

        token = self.settings["discogs_token"]

        def answer(query, error):
            if error is not None:
                self.log("Could not turn %s into a search: %s", (text, error))

            done(text, query)

        self.in_background(lambda: seek_links.resolve(text, token), answer)

    def outgoing_global_search_event(self, text):
        """For a link that is still a link when Enter is pressed. Usually the search box has replaced it by then."""

        if not self.settings["resolve_links"] or not seek_links.provider(text):
            return None

        # ponytail: the window waits for this, for up to 6 seconds on a bad connection. Nicotine+
        # has no way to answer later, so a real fix needs a change there.
        try:
            query = seek_links.resolve(text, self.settings["discogs_token"])

        except seek_links.LinkError as error:
            self.log("Could not turn %s into a search: %s", (text, error))
            return None

        self.log('Searching for "%s"', query)
        return (query,)

    # Users #

    def _count_earlier_downloads(self):
        """Start from what is already known, instead of from zero."""

        counts = {}

        for transfer in core.downloads.transfers.values():
            if transfer.status == "Finished":
                counts[transfer.username] = counts.get(transfer.username, 0) + 1

        # The Seek app for macOS, which this plugin grew out of
        app_state = os.path.expanduser("~/Library/Application Support/Seek/data/seek-state.json")

        try:
            with open(app_state, encoding="utf-8") as handle:
                peers = json.load(handle)["peers"]

            for username, record in peers.items():
                # The two may have counted the same files, so do not add them up
                counts[username] = max(counts.get(username, 0), int(record["ok"]))

        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            pass

        return {username: count for username, count in counts.items() if count > 0}

    def user_text(self, username):
        """The name, and how many downloads from there worked."""

        worked = self.counts.get(username, 0)
        failed = len(self.downloads.failures.get(username, ()))

        if not self.settings["show_user_counts"] or not worked + failed:
            return username

        return f"{username}  ↓{worked} of {worked + failed}" if failed else f"{username}  ↓{worked}"

    def trust(self, username):
        """1 for somebody who usually delivers, -1 for somebody who usually does not, 0 for a stranger."""

        worked = self.counts.get(username, 0)
        failed = len(self.downloads.failures.get(username, ()))
        return (worked > failed) - (worked < failed)

    def uncount(self, username):
        """A rejected file is no reason to trust somebody."""

        self.counts[username] = self.counts.get(username, 0) - 1

        if self.counts[username] <= 0:
            del self.counts[username]

        self._save("users.json", self.counts)

    # Spectrum #

    @staticmethod
    def key(username, virtual_path):
        return f"{username}\n{virtual_path}"

    def picture_path(self, key):
        return os.path.join(self.folder, "spectrums",
                            hashlib.sha1(key.encode("utf-8", "replace")).hexdigest() + ".png")

    def download_finished_notification(self, user, virtual_path, real_path):

        self.counts[user] = self.counts.get(user, 0) + 1
        self._save("users.json", self.counts)
        self.downloads.on_finished(user, virtual_path, real_path)
        self.wishes.on_finished(user, virtual_path, real_path)

        if self.settings["check_downloads"] and seek_spectrum.is_audio(real_path):
            self.check(user, virtual_path, real_path)

        if self.ui is not None:
            self.ui.refresh()

    def check(self, user, virtual_path, real_path):
        """Queue a check. Files are checked one at a time, in the background."""

        key = self.key(user, virtual_path)

        if key not in self.pending:
            self.pending.add(key)
            self.failed.pop(key, None)
            self.jobs.put((key, real_path))

    def _work(self, jobs):

        while True:
            job = jobs.get()

            if job is None:
                return

            key, path = job
            finding = error = None

            try:
                finding = seek_spectrum.check(path)
                picture = self.picture_path(key)
                os.makedirs(os.path.dirname(picture), exist_ok=True)

                with open(picture, "wb") as handle:
                    handle.write(finding.pop("png"))

            except seek_spectrum.SpectrumError as problem:
                error = str(problem)

            except Exception as problem:
                error = f"{type(problem).__name__}: {problem}"

            events.invoke_main_thread(self.safely(self._checked), key, path, finding, error)

    def _checked(self, key, path, finding, error):

        self.pending.discard(key)
        name = os.path.basename(path)

        if error:
            self.failed[key] = error
            self.log("Could not check %s: %s", (name, error))

        else:
            self.results.pop(key, None)
            self.results[key] = finding

            waiting = {self.key(claim["username"], file_path)
                       for claim in self.wishes.claims.values() for file_path in claim["files"]}

            for oldest in [key for key in self.results if key not in waiting][:-self.MAX_RESULTS]:
                del self.results[oldest]

                try:
                    os.remove(self.picture_path(oldest))
                except OSError:
                    pass

            self._save("results.json", self.results)
            self.log("%s: %s", (name, finding["text"]))

        if self.ui is not None:
            self.ui.refresh(key)
