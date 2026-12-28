# SPDX-License-Identifier: GPL-3.0-or-later
"""python3 tests/test_tags.py (with ffmpeg, it also tries real files of every kind)"""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "seek"))

import seek_links
import seek_tags

EMPTY = dict.fromkeys(seek_tags.FIELDS, "")
KINDS = {"flac": "flac", "mp3": "libmp3lame", "wav": "pcm_s16le", "aiff": "pcm_s16be", "m4a": "aac", "opus": "libopus"}
JPEG = b"\xff\xd8\xff\xe0" + b"x" * 500


def tags(**more):
    return {**EMPTY, **more}


def track(number, title, artist="Burial", disc=0):
    return {"title": title, "artist": artist, "number": number, "disc": disc}


class TagsTest(unittest.TestCase):

    @unittest.skipUnless(shutil.which("ffmpeg"), "needs ffmpeg")
    def test_real_files(self):

        def sound(path):
            return subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-map", "0:a", "-f", "md5", "-"],
                                  capture_output=True, check=True).stdout

        with tempfile.TemporaryDirectory() as folder:
            for kind, codec in KINDS.items():
                with self.subTest(kind):
                    path = os.path.join(folder, "a." + kind)
                    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=duration=1", "-c:a", codec,
                                    path], check=True, stdin=subprocess.DEVNULL)
                    before = sound(path)
                    seek_tags.write(path, {"title": "Ärchangel", "artist": "Burial", "date": "2007",
                                           "tracknumber": "2"})
                    seek_tags.write(path, {"album": "Untrue", "albumartist": "Burial", "artist": ""})
                    self.assertEqual(seek_tags.read(path), tags(
                        title="Ärchangel", date="2007", tracknumber="2", album="Untrue", albumartist="Burial"))
                    self.assertTrue(seek_tags.set_cover(path, (JPEG, "image/jpeg")))
                    self.assertFalse(seek_tags.set_cover(path, (JPEG, "image/jpeg")))   # Never over one that is there
                    self.assertEqual(seek_tags.read(path)["title"], "Ärchangel")
                    self.assertGreater(os.path.getsize(path), 500)
                    seek_tags.set_cover(path, None)
                    self.assertTrue(seek_tags.set_cover(path, (JPEG, "image/jpeg")))
                    seek_tags.set_cover(path, None)
                    self.assertEqual(sound(path), before)

    def test_not_music(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "a.flac")
            with open(path, "wb") as handle:
                handle.write(b"nothing")
            with self.assertRaises(seek_tags.TagError):
                seek_tags.read(path)

    def test_folder(self):
        def folder(*files):
            found = seek_tags.folder_for(files)
            return found and found.replace(os.sep, "/")

        one = tags(artist="Burial", album="Untrue", date="2007-11-05")
        self.assertEqual(folder(one, one), "Burial/2007 - Untrue")
        self.assertEqual(folder(tags(artist="AC/DC", album="What?")), "AC_DC/What_")
        self.assertEqual(folder(one, tags(artist="Zomby", album="Untrue")), "Various Artists/2007 - Untrue")
        self.assertEqual(folder(one, tags(artist="Burial & X", album="Untrue", albumartist="Burial")),
                         "Burial/2007 - Untrue")
        self.assertIsNone(folder(tags(artist="Burial")))
        self.assertIsNone(folder(tags(artist="..", album="..")))
        self.assertIsNone(folder())

    def test_matching(self):
        files = {"01 Untitled.flac": tags(tracknumber="1/3"), "02 archangel.flac": tags(tracknumber="02/3"),
                 "x.flac": tags(title="Near Dark", tracknumber="3")}
        release = {"title": "Untrue", "artist": "Burial", "date": "2007", "tracks": [
            track(1, "[untitled]"), track(2, "Archangel"), track(3, "Near Dark")]}
        changes = seek_tags.propose(files, release)
        self.assertEqual({change[1:] for change in changes if change[0].startswith("02")}, {
            ("title", "", "Archangel"), ("artist", "", "Burial"), ("album", "", "Untrue"),
            ("albumartist", "", "Burial"), ("date", "", "2007")})
        self.assertNotIn("title", [change[1] for change in changes if change[0] == "x.flac"])
        fixed = {path: {**found, **{field: better for name, field, _now, better in changes if name == path}}
                 for path, found in files.items()}
        self.assertEqual(seek_tags.propose(fixed, release), [])

    def test_wrong_release_changes_nothing(self):
        files = {"01 Archangel.flac": tags(tracknumber="1"), "02 Near Dark.flac": tags(tracknumber="2")}
        other = {"title": "X", "artist": "Y", "date": "", "tracks": [track(n, f"Song {n}") for n in (1, 2, 3)]}
        self.assertEqual(seek_tags.propose(files, other), [])

    def test_same_number_on_two_discs(self):
        files = {"a": tags(title="One", tracknumber="1", discnumber="2"), "b": tags(title="One", tracknumber="1",
                                                                                 discnumber="1")}
        matches = seek_tags.match_tracks(files, [track(1, "One", "X", 1), track(1, "One", "Y", 2)])
        self.assertEqual((matches["a"]["artist"], matches["b"]["artist"]), ("Y", "X"))

    def test_musicbrainz(self):
        busy = seek_links.LinkError("busy")
        busy.status = 503
        answer = {"releases": [
            {"id": "a", "score": 100, "title": "Untrue", "track-count": 2, "date": "2007-11-05",
             "artist-credit": [{"name": "Burial", "joinphrase": " & "}, {"name": "X"}], "media": [{"format": "CD"}],
             "label-info": [{"label": None}, {"label": {"name": "Hyperdub"}}]},
            {"id": "b", "score": 90, "title": "Untrue", "track-count": 13},
            {"id": "c", "score": 40, "title": "Else"}]}
        with patch.object(seek_tags.time, "sleep"), \
                patch.object(seek_links, "_fetch_json", side_effect=[busy, answer]) as fetch:
            found = seek_tags.find_releases('Bur"ial', "Untrue [FLAC]", 13)
        self.assertEqual([release["id"] for release in found], ["b", "a"])
        self.assertEqual(found[1]["name"], "Burial & X - Untrue  (2007, CD, Hyperdub, 2 tracks)")
        self.assertIn("release%3A%22Untrue%22+AND+artist%3A%22Bur+ial%22", fetch.call_args.args[0])
        with patch.object(seek_tags.time, "sleep"), patch.object(seek_links, "_fetch_json", side_effect=busy):
            with self.assertRaisesRegex(seek_links.LinkError, "too busy"):
                seek_tags.find_releases("a", "b", 1)

    def test_cover(self):
        missing = seek_links.LinkError("404")
        records = {"data": [{"title": "Other", "artist": {"name": "Burial"}, "cover_big": "wrong"},
                            {"title": "Untrue", "artist": {"name": "Burial"}, "cover_big": "right"}]}
        with patch.object(seek_links, "_fetch_bytes", side_effect=[missing, JPEG]) as fetch, \
                patch.object(seek_links, "_fetch_json", return_value=records):
            self.assertEqual(seek_tags.find_cover("id", "Burial", "Untrue"), (JPEG, "image/jpeg"))
        self.assertEqual(fetch.call_args.args[0], "right")
        with patch.object(seek_links, "_fetch_bytes", return_value=b"<html>"):
            self.assertIsNone(seek_tags.find_cover("id", "Burial", "Untrue"))


if __name__ == "__main__":
    unittest.main()
