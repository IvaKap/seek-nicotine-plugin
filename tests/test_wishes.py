# SPDX-License-Identifier: GPL-3.0-or-later
"""The whole way of a wish, with the real Nicotine+ download list and nothing on the network.

PYTHONPATH=/path/to/nicotine-plus python3 tests/test_wishes.py
"""
import importlib.util
import os
import shutil
import sys
import tempfile
import unittest

from types import SimpleNamespace
from unittest.mock import patch

FOLDER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "seek")
sys.path.insert(0, FOLDER)

try:
    from pynicotine import slskmessages
    from pynicotine.config import config
    from pynicotine.core import core
    from pynicotine.events import events
except ImportError:
    raise SystemExit(__doc__) from None

import seek_rules
import seek_wishes

spec = importlib.util.spec_from_file_location("seek", os.path.join(FOLDER, "__init__.py"))
seek = importlib.util.module_from_spec(spec)
spec.loader.exec_module(seek)

WISH = "Digit Red Shape"
FLAC = {4: 44100, 5: 16}


class WishesTest(unittest.TestCase):

    def setUp(self):
        self.home = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.home)
        self.music = os.path.join(self.home, "Music")
        self.trash = os.path.join(self.home, "Trash")
        os.makedirs(self.trash)

        config.data_folder_path = self.home
        config.config_file_path = os.path.join(self.home, "config")
        core.init_components(enabled_components={"pluginhandler", "network_filter", "users", "shares", "search",
                                                 "downloads", "transfers", "statistics"} - {"transfers"})
        config.sections["transfers"]["downloaddir"] = self.music
        config.sections["transfers"]["incompletedir"] = os.path.join(self.home, "incomplete")
        self.addCleanup(core.quit)
        core.users.login_status = 2

        self.now = 1000.0
        self.asked = []
        self.expected = []
        events.connect("queue-network-message",
                       lambda message: self.expected.append(getattr(message, "response_id", None)))
        for patcher in (patch.object(seek_wishes.time, "time", lambda: self.now),
                        patch.object(type(core), "send_message_to_peer", lambda _core, *args: self.asked.append(args)),
                        patch.object(seek.Plugin, "log"),
                        patch.object(seek_wishes, "move_to_trash",
                                     lambda path: shutil.move(path, os.path.join(self.trash, os.path.basename(path))))):
            patcher.start()
            self.addCleanup(patcher.stop)

        if "autosearch" in config.sections["server"]:
            config.sections["server"]["autosearch"].clear()     # Nicotine+ 3.3 keeps the wishes of the last test

        core.search.add_wish(WISH)
        self.plugin = seek.Plugin()
        self.plugin.settings["auto_download"] = True
        self.plugin.counts = {}
        self.plugin.ui = SimpleNamespace(refresh=lambda *_: None, highlight=lambda: None)
        self.wishes = self.plugin.wishes = seek_wishes.Wishes(self.plugin)

    def results(self, username, *paths, attributes=FLAC, free=True, wish=WISH):
        token = next(token for token, search in core.search.searches.items() if search.term == wish)
        self.wishes.on_results(SimpleNamespace(
            token=token, username=username, freeulslots=free, inqueue=0, ulspeed=1,
            list=[(1, path, 4, None, attributes) for path in paths]))

    def wait(self, seconds=31):
        self.now += seconds
        self.wishes.tick()

    def finish(self, *paths, username="anna", content=b"data"):
        for path in paths:
            transfer = core.downloads.transfers[username + path]
            os.makedirs(transfer.folder_path, exist_ok=True)
            real_path = os.path.join(transfer.folder_path, path.rpartition("\\")[2])
            with open(real_path, "wb") as handle:
                handle.write(content)
            transfer.status = "Finished"
            self.plugin.download_finished_notification(username, path, real_path)

    def checked(self):
        while not self.plugin.jobs.empty():
            key, path = self.plugin.jobs.get()
            self.plugin._checked(key, path, {"level": "good", "short": "", "text": "", "nyquist": 1}, None)
        self.wishes.tick()

    def files(self, folder):
        return sorted(os.path.relpath(os.path.join(root, name), folder).replace(os.sep, "/")
                      for root, _folders, names in os.walk(folder) for name in names)

    def downloading(self):
        return sorted(core.downloads.transfers)

    def test_keep_a_track(self):
        path = "x\\Digit - Red Shape.flac"
        self.results("bob", path, free=False)
        self.results("anna", path)
        self.assertEqual(self.downloading(), [])            # Still collecting
        self.wait()
        self.assertEqual(self.downloading(), ["anna" + path])
        self.assertFalse(self.wishes.claims[WISH]["ready"])
        self.wishes.decide(WISH, True)                      # Too early, so nothing happens
        self.finish(path)
        self.wishes.tick()
        self.assertFalse(self.wishes.claims[WISH]["ready"])  # Not before the check is done
        self.checked()
        self.assertEqual(self.wishes.status(WISH), ("Ready for you", 0))
        self.assertEqual(self.files(self.music), [f"Seek - waiting for review/{WISH}/Digit - Red Shape.flac"])

        # Survives a restart
        self.wishes = self.plugin.wishes = seek_wishes.Wishes(self.plugin)
        self.assertIsNone(self.wishes.decide(WISH, True))
        self.assertEqual(self.files(self.music), ["Digit - Red Shape.flac"])
        self.assertEqual(os.listdir(self.music), ["Digit - Red Shape.flac"])
        self.assertEqual(self.wishes.names(), [])
        self.assertEqual(self.wishes.claims, {})
        self.assertEqual(core.downloads.transfers["anna" + path].folder_path, self.music)
        self.assertEqual(self.plugin.counts, {"anna": 1})

    def test_reject_goes_to_the_trash_and_tries_the_next_copy_once(self):
        path = "x\\Digit - Red Shape.flac"
        self.results("anna", path)
        self.results("bob", path, free=False)
        self.wait()
        self.finish(path)
        self.checked()
        self.wishes.decide(WISH, False)
        self.assertEqual(self.files(self.trash), ["Digit - Red Shape.flac"])
        self.assertEqual(self.files(self.music), [])
        self.assertEqual(self.downloading(), ["bob" + path])
        self.assertEqual(self.plugin.counts, {})
        self.assertEqual(self.wishes.names(), [WISH])

        # The rejected copy is never taken again
        self.wishes._abandon(WISH)
        self.results("anna", path)
        self.wait()
        self.assertEqual(self.downloading(), [])

    def test_keep_never_replaces_a_file(self):
        os.makedirs(self.music)
        with open(os.path.join(self.music, "Digit - Red Shape.flac"), "w", encoding="utf-8") as handle:
            handle.write("mine")
        path = "x\\Digit - Red Shape.flac"
        self.results("anna", path)
        self.wait()
        self.finish(path)
        self.checked()
        self.wishes.decide(WISH, True)
        self.assertEqual(self.files(self.music), ["Digit - Red Shape (1).flac", "Digit - Red Shape.flac"])
        with open(os.path.join(self.music, "Digit - Red Shape.flac"), encoding="utf-8") as handle:
            self.assertEqual(handle.read(), "mine")

    def test_failed_trash_keeps_everything(self):
        path = "x\\Digit - Red Shape.flac"
        self.results("anna", path)
        self.wait()
        self.finish(path)
        self.checked()
        with patch.object(seek_wishes, "move_to_trash", side_effect=OSError("no trash")):
            self.assertIn("no trash", self.wishes.decide(WISH, False))
        self.assertTrue(self.wishes.claims[WISH]["ready"])
        self.assertEqual(len(self.files(self.music)), 1)

    def test_release(self):
        self.wishes.set_kind(WISH, seek_rules.RELEASE)
        folder = "x\\Digit - Red Shape\\"
        one, two, cover = (folder + name for name in ("1.flac", "2.flac", "cover.jpg"))
        self.results("anna", one, two)
        self.wait()
        self.assertEqual(self.downloading(), ["anna" + one, "anna" + two])
        self.assertTrue(self.asked)                         # For the rest of the folder

        core.downloads.enqueue_download("anna", cover, size=4, folder_path=core.downloads.transfers[
            "anna" + one].folder_path)
        self.finish(one, two)
        self.checked()
        self.assertFalse(self.wishes.claims[WISH]["ready"])
        self.finish(cover)
        self.checked()
        self.assertTrue(self.wishes.claims[WISH]["ready"])
        self.assertEqual(sorted(self.wishes.audio(WISH)), [one, two])

        self.wishes.decide(WISH, False, two)
        self.assertEqual(self.files(self.trash), ["2.flac"])
        self.assertIn(WISH, self.wishes.claims)
        self.wishes.decide(WISH, True, one)
        self.assertEqual(self.files(self.music), ["Digit - Red Shape/1.flac", "Digit - Red Shape/cover.jpg"])
        self.assertEqual(self.wishes.names(), [])

    def test_the_rest_of_a_folder(self):
        self.wishes.set_kind(WISH, seek_rules.RELEASE)
        folder = "x\\Digit - Red Shape"
        self.results("anna", folder + "\\1.flac", folder + "\\2.flac")
        self.wait()
        names = ("1.flac", "2.flac", "3.flac", "cover.jpg")
        self.answer("anna", folder, names)
        self.assertEqual(self.downloading(), ["anna" + folder + "\\" + name for name in names])
        self.assertEqual(len({transfer.folder_path for transfer in core.downloads.transfers.values()}), 1)

    def answer(self, username, folder, names):
        """Somebody says what is in a folder. Goes through Nicotine+ first, as it really does."""

        msg = SimpleNamespace(username=username, dir=folder, token=1, list={
            folder: [(1, name, 4, None, {}) for name in names], folder + "\\More": [(1, "4.flac", 4, None, {})]})
        questions = []
        events.connect("download-large-folder", lambda *args: questions.append(args))

        if hasattr(slskmessages, "AddAllowedResponse"):     # Otherwise the network thread skips the list
            self.assertIn(username + folder, self.expected)

        events.emit("folder-contents-response", msg)

        self.plugin.downloads.on_folder(msg)
        self.assertEqual(questions, [])

    def test_two_songs_from_a_pile_of_songs(self):
        folder = "Music\\Pile"
        shown = [(folder + f"\\{number}.flac", 4, FLAC) for number in (1, 2)]
        for size in (2000, 40):     # Nicotine+ would ask about the first, and download the second at once
            self.plugin.downloads.get_folder("anna", folder, shown)
            self.assertEqual(len(self.asked), 1)
            self.asked.clear()
            self.answer("anna", folder, [f"{number}.flac" for number in range(size)] + ["cover.jpg"])
            self.assertEqual(self.downloading(), ["anna" + path for path, _size, _attributes in shown])

    def test_a_download_that_fails(self):
        path = "x\\Digit - Red Shape.flac"
        self.results("anna", path)
        self.results("bob", path, free=False)
        self.wait()
        core.downloads.transfers["anna" + path].status = "Connection timeout"
        self.wait(300)
        self.assertEqual(self.downloading(), ["anna" + path])
        core.users.login_status = 0                         # Our own connection is down: nobody's fault
        self.wait(900)
        core.users.login_status = 2
        self.wait(300)
        self.assertEqual(self.downloading(), ["anna" + path])
        self.wait(400)
        self.assertEqual(self.downloading(), ["bob" + path])

    def test_a_release_missing_a_file(self):
        self.wishes.set_kind(WISH, seek_rules.RELEASE)
        one, two = "x\\Digit - Red Shape\\1.flac", "x\\Digit - Red Shape\\2.flac"
        self.results("anna", one, two)
        self.wait()
        self.finish(one)
        core.downloads.transfers["anna" + two].status = "Cancelled"
        self.checked()
        self.assertFalse(self.wishes.claims[WISH]["ready"])
        self.wait(700)
        self.assertEqual(self.wishes.status(WISH), ("Ready, but some files never came", 0))
        self.assertEqual(list(self.wishes.audio(WISH)), [one])

    def test_taken_off_the_download_list(self):
        path = "x\\Digit - Red Shape.flac"
        self.results("anna", path)
        self.wait()
        core.downloads.clear_downloads([core.downloads.transfers["anna" + path]])
        self.wait()
        self.assertEqual(self.wishes.claims, {})
        self.results("anna", path)
        self.wait()
        self.assertEqual(self.downloading(), [])

    def test_a_crash_is_not_a_rejection(self):
        path = "x\\Digit - Red Shape.flac"
        self.results("anna", path)
        self.wait()
        core.downloads.clear_downloads()
        self.wishes = self.plugin.wishes = seek_wishes.Wishes(self.plugin)
        self.wait()
        self.assertEqual(self.wishes.claims, {})
        self.results("anna", path)
        self.wait()
        self.assertEqual(self.downloading(), ["anna" + path])

    def test_import_adds_only_what_is_new(self):
        self.assertEqual(self.wishes.add(["digit - red shape", "New One", "new one"], seek_rules.RELEASE), 1)
        self.assertEqual(sorted(self.wishes.names()), [WISH, "New One"])
        self.assertEqual(self.wishes.kind("New One"), seek_rules.RELEASE)
        self.assertEqual(self.wishes.kind(WISH), seek_rules.TRACK)

    def test_leaves_your_own_downloads_alone(self):
        path = "x\\Digit - Red Shape.flac"
        core.downloads.enqueue_download("anna", path, size=4)
        self.results("anna", path)
        self.wait()
        self.assertEqual(self.wishes.claims, {})
        self.assertEqual(core.downloads.transfers["anna" + path].folder_path, self.music)

    def test_switched_off(self):
        path = "x\\Digit - Red Shape.flac"
        self.plugin.settings["auto_download"] = False
        self.results("anna", path)
        self.plugin.settings["auto_download"] = True
        self.wishes.set_kind(WISH, seek_rules.NOTHING)
        self.results("anna", path)
        self.wait()
        self.assertEqual(self.downloading(), [])

    def test_waiting_files_keep_their_finding(self):
        path = "x\\Digit - Red Shape.flac"
        self.results("anna", path)
        self.wait()
        self.finish(path)
        self.checked()
        self.plugin.MAX_RESULTS = 1
        for name in "ab":
            self.plugin._checked(name, name, {"text": ""}, None)
        self.assertEqual(list(self.plugin.results), ["anna\n" + path, "b"])

    def test_an_error_never_reaches_nicotine(self):
        def broken():
            raise ValueError
        self.assertIsNone(self.plugin.safely(broken)())


if __name__ == "__main__":
    unittest.main()
