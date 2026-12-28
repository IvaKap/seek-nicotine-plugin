# SPDX-License-Identifier: GPL-3.0-or-later
"""Needs the Nicotine+ source code: PYTHONPATH=/path/to/nicotine-plus python3 tests/test_plugin.py"""
import importlib.util
import json
import os
import shutil
import sys
import wave
import tempfile
import threading
import unittest

from types import SimpleNamespace
from unittest.mock import patch

FOLDER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "seek")
sys.path.insert(0, FOLDER)

try:
    from pynicotine.config import config
    from pynicotine.core import core
except ImportError:
    raise SystemExit(__doc__) from None

spec = importlib.util.spec_from_file_location("seek", os.path.join(FOLDER, "__init__.py"))
seek = importlib.util.module_from_spec(spec)
spec.loader.exec_module(seek)


class PluginTest(unittest.TestCase):

    def setUp(self):
        self.home = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.home)
        for patcher in (patch.object(config, "data_folder_path", self.home),
                        patch.dict(os.environ, {"HOME": self.home, "USERPROFILE": self.home}),
                        patch.object(core, "downloads", SimpleNamespace(transfers={}), create=True),
                        patch.object(core, "users", SimpleNamespace(login_status=2), create=True),
                        patch.object(seek.Plugin, "log")):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.plugin = seek.Plugin()
        self.plugin.wishes = SimpleNamespace(claims={}, on_finished=lambda *_: None, has_file=lambda *_: False)

    def test_earlier_downloads_are_counted_once(self):
        core.downloads.transfers = {i: SimpleNamespace(username=user, status=status) for i, (user, status) in enumerate(
            [("a", "Finished"), ("a", "Finished"), ("a", "Paused"), ("b", "Queued")])}
        path = os.path.join(self.home, "Library/Application Support/Seek/data")
        os.makedirs(path)
        with open(os.path.join(path, "seek-state.json"), "w", encoding="utf-8") as handle:
            json.dump({"peers": {"a": {"ok": 1}, "c": {"ok": 7}, "d": {"ok": 0}}}, handle)
        self.assertEqual(self.plugin._count_earlier_downloads(), {"a": 2, "c": 7})

    def test_finished_download_is_counted_saved_and_queued_once(self):
        self.plugin.download_finished_notification("a", "X\\y.flac", "/tmp/y.flac")
        self.plugin.download_finished_notification("a", "X\\y.flac", "/tmp/y.flac")
        self.plugin.download_finished_notification("a", "X\\cover.jpg", "/tmp/cover.jpg")
        self.assertEqual(self.plugin._load("users.json"), {"a": 3})
        self.assertEqual(self.plugin.jobs.qsize(), 1)

    def test_a_file_that_failed_many_times_is_one_failure(self):
        file = SimpleNamespace(username="a", virtual_path="X\\y.flac")
        for status in ("Cancelled", "Connection timeout", "Paused", "User logged off"):
            self.plugin.downloads.on_abort(file, status)
        self.assertEqual((self.plugin.user_text("a"), self.plugin.trust("a")), ("a  ↓0 of 1", -1))
        self.assertEqual(self.plugin._load("failures.json"), {"a": ["X\\y.flac"]})
        self.plugin.download_finished_notification("a", "X\\y.flac", "/tmp/y.flac")
        self.assertEqual((self.plugin.user_text("a"), self.plugin.trust("a")), ("a  ↓1", 1))
        self.assertEqual((self.plugin.user_text("b"), self.plugin.trust("b")), ("b", 0))
        core.users.login_status = 0     # Our own connection broke
        self.plugin.downloads.on_abort(file, "Connection closed")
        self.assertEqual(self.plugin.downloads.failures, {})

    def test_stuck_downloads(self):
        moving, queued = (SimpleNamespace(username="a", virtual_path=status, status=status, current_byte_offset=5,
                                          queue_position=3) for status in ("Transferring", "Queued"))
        given_up = []
        core.downloads.transfers = {"a" + file.status: file for file in (moving, queued)}
        core.downloads.abort_downloads = lambda files, status: given_up.extend(files)
        downloads = self.plugin.downloads
        clock = patch.object(seek.seek_downloads.time, "time").start()
        self.addCleanup(patch.stopall)

        def at(seconds):
            clock.return_value = seconds
            downloads.tick()
            return downloads.stuck_for(moving), downloads.stuck_for(queued)

        self.assertEqual(at(0), (None, None))
        self.assertEqual(at(130), ("Stuck for 2 min", None))
        moving.current_byte_offset = 6
        self.assertEqual(at(200), (None, None))
        self.assertEqual(at(799), ("Stuck for 9 min", None))
        self.assertEqual(given_up, [])
        self.assertEqual(at(801), (None, None))
        self.assertEqual(given_up, [moving])
        moving.status = "Connection timeout"
        self.assertEqual(at(7300), (None, "Queue stuck for 2 h"))
        self.assertEqual(given_up, [moving])

    def test_sorting(self):

        def song(name, **tags):
            path = os.path.join(root, name)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with wave.open(path, "wb") as handle:
                handle.setparams((1, 2, 8000, 0, "NONE", ""))
                handle.writeframes(bytes(1000))
            if tags:
                seek.seek_downloads.seek_tags.write(path, tags)
            return path

        def names():
            return sorted(os.path.relpath(os.path.join(folder, name), root).replace(os.sep, "/")
                          for folder, _folders, files in os.walk(root) for name in files)

        with tempfile.TemporaryDirectory() as root:
            untrue = {"artist": "Burial", "album": "Untrue", "date": "2007"}
            paths = [song("dl/CD1/1.wav", **untrue), song("dl/CD2/1.wav", **untrue), song("dl/loose/2.wav")]
            cover = os.path.join(root, "dl", "CD1", "cover.jpg")
            with open(cover, "w", encoding="utf-8"):
                pass
            core.downloads.get_default_download_folder = lambda *_: root
            transfer = SimpleNamespace(username="a", virtual_path="X\\1.wav", status="Finished",
                                       folder_path=os.path.dirname(paths[0]))
            waiting = SimpleNamespace(username="a", virtual_path="X\\2.wav", status="Queued")
            core.downloads.transfers = {"aX\\1.wav": transfer, "aX\\2.wav": waiting}
            downloads = self.plugin.downloads

            self.plugin.settings["organise"] = True
            downloads.on_finished("a", transfer.virtual_path, paths[0])
            downloads._sort_arrived(seek.seek_downloads.time.time())
            self.assertIn("dl/CD1/1.wav", names())              # The rest of the folder is still coming
            waiting.status = "Finished"
            downloads._sort_arrived(seek.seek_downloads.time.time())
            self.assertEqual(downloads.arrived, {})
            self.assertEqual(transfer.folder_path, os.path.join(root, "Burial", "2007 - Untrue", "CD1"))

            moved, problem = downloads.sort({paths[1]: None}, [cover])
            self.assertEqual((len(moved), problem), (2, None))
            self.assertIn("no artist", downloads.sort({paths[2]: None})[1])
            again = song("other/1.wav", **untrue)
            song("Burial/2007 - Untrue/1.wav", **untrue)
            downloads.sort({again: None})                       # Never over a file that is there
            self.assertEqual(names(), [
                "Burial/2007 - Untrue/1 (1).wav", "Burial/2007 - Untrue/1.wav", "Burial/2007 - Untrue/CD1/1.wav",
                "Burial/2007 - Untrue/CD1/cover.jpg", "Burial/2007 - Untrue/CD2/1.wav", "dl/loose/2.wav"])
            self.assertFalse(os.path.exists(os.path.join(root, "other")))
            with tempfile.TemporaryDirectory() as elsewhere:
                outside = shutil.copy(again.replace("other", os.path.join("Burial", "2007 - Untrue")), elsewhere)
                self.assertIn("not in your download folder", downloads.sort({outside: None})[1])
                self.assertTrue(os.path.exists(outside))

    def test_damaged_file_is_kept_aside(self):
        os.makedirs(self.plugin.folder)
        path = os.path.join(self.plugin.folder, "users.json")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("{")
        self.assertIsNone(self.plugin._load("users.json"))
        self.assertTrue(os.path.isfile(path + ".damaged"))

    def test_old_findings_are_dropped(self):
        self.plugin.MAX_RESULTS = 2
        for name in "abc":
            self.plugin._checked(name, name, {"text": ""}, None)
        self.assertEqual(list(self.plugin.results), ["b", "c"])

    def test_a_link_is_looked_up_in_the_background(self):
        def look_up(**result):
            answers = []
            finished = threading.Event()

            def in_main_thread(function, *args):
                function(*args)
                finished.set()

            with patch.object(seek.seek_links, "resolve", **result), \
                    patch.object(type(seek.events), "invoke_main_thread", lambda _events, *args: in_main_thread(*args)):
                self.plugin.look_up_link("link", lambda *answer: answers.append(answer))
                self.assertTrue(finished.wait(5))
            return answers

        self.assertEqual(look_up(return_value="artist title"), [("link", "artist title")])
        self.assertEqual(look_up(side_effect=seek.seek_links.LinkError("no")), [("link", None)])

    def test_ordinary_searches_are_left_alone(self):
        self.assertIsNone(self.plugin.outgoing_global_search_event("burial untrue"))
        with patch.object(seek.seek_links, "resolve", side_effect=seek.seek_links.LinkError("no")):
            self.assertIsNone(self.plugin.outgoing_global_search_event("https://youtu.be/x"))


if __name__ == "__main__":
    unittest.main()
