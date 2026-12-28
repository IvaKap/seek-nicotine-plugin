# SPDX-License-Identifier: GPL-3.0-or-later
"""python3 tests/test_rules.py"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "seek"))

import seek_rules as rules

FLAC = {1: 300, 4: 44100, 5: 16}
MP3 = {0: 320, 1: 300, 2: 0}


SIZE = 30_000_000


def track(wish, path, attributes=FLAC, **options):
    return bool(rules.find_copies("a", [(path, SIZE, attributes)], rules.TRACK, rules.words(wish), **options))


class RulesTest(unittest.TestCase):

    def test_the_right_track(self):
        for wish, path in (
            ("Digit Red Shape", "Music\\Digit\\Red Shape EP\\01 Red Shape.flac"),
            ("Digit Red Shape", "x\\Digit_-_Red_Shape.flac"),
            ("Acuren - Seashore", "x\\Acuren - Seashore (Original Mix).flac"),
            ("Röyksopp Don't Go", "x\\Royksopp\\03 Dont Go.flac"),
            ("Someone Song (Other Remix)", "x\\Someone - Song (Other Remix).flac"),
        ):
            self.assertTrue(track(wish, path), path)

    def test_not_the_right_track(self):
        for wish, path in (
            ("Digit Red Shape", "Digit\\Red Shape EP\\02 Intro.flac"),              # Same release, other track
            ("Digit Red Shape", "Digit - Red Shape EP\\Digit - Intro.flac"),
            ("Digit Red Shape", "x\\Digit - Red Shape (Someone Remix).flac"),
            ("Digit Red Shape", "x\\Fred Digital - Red Shape.flac"),                 # Whole words only
            ("Digit Red Shape", "x\\Digit - Red Shape.jpg"),
        ):
            self.assertFalse(track(wish, path), path)

    def test_minus_and_star(self):
        self.assertFalse(track("Digit Shape", "x\\Digit - Shape (Demo).flac", unwanted=["demo"]))
        self.assertTrue(track("igit Shape", "x\\Digit - Shape.flac", partial=True))

    def test_quality(self):
        def mp3(attributes, **options):
            return track("a b", "x\\a b.mp3", attributes, **options)

        self.assertTrue(mp3(MP3))
        self.assertFalse(mp3({0: 192}))
        self.assertFalse(mp3({}))
        self.assertFalse(mp3(None))
        self.assertTrue(mp3({}, lowest_kbps=0))
        self.assertFalse(mp3(MP3, lossless_only=True))
        self.assertTrue(track("a b", "x\\a b.flac", {}, lossless_only=True))

    def test_release(self):
        folder = "x\\Aschka - Cinnabar [2021]\\"
        files = [(folder + name, SIZE, FLAC) for name in ("01 One.flac", "02 Two.flac")]
        wish = rules.words("Aschka Cinnabar")
        copies = rules.find_copies("a", [*files, (folder + "cover.jpg", 1, {})], rules.RELEASE, wish)
        self.assertEqual([(len(copy["files"]), copy["source"]) for copy in copies], [(2, folder[:-1])])
        # A single track, a release with a poor file in it, and another release by the same artist
        self.assertFalse(rules.find_copies("a", files[:1], rules.RELEASE, wish))
        self.assertFalse(rules.find_copies("a", [*files, (folder + "03.mp3", SIZE, {0: 128})], rules.RELEASE, wish))
        other = [("x\\Aschka Cinnabar\\Heights\\" + name, SIZE, FLAC) for name in ("1.flac", "2.flac")]
        self.assertFalse(rules.find_copies("a", other, rules.RELEASE, wish))

    def test_best_first(self):
        def copy(username, lossless=True, free=True, queue=0, speed=1, files=1, kind=rules.TRACK):
            return {"username": username, "lossless": lossless, "free": free, "queue": queue, "speed": speed,
                    "files": [None] * files, "kind": kind}

        def order(*copies, counts=()):
            ordered = rules.best_first(list(copies), lambda name: dict(counts).get(name, 0))
            return "".join(copy["username"] for copy in ordered)

        self.assertEqual(order(copy("m", lossless=False), copy("q", free=False), copy("s"), copy("f", speed=9),
                               copy("k"), counts={"k": 3}), "kfsqm")
        self.assertEqual(order(*(copy(name, files=files, kind=rules.RELEASE)
                                 for name, files in (("a", 8), ("b", 8), ("c", 3)))), "ab")

    def test_real_kbps(self):
        def mp3(kbps, claimed, seconds=300, vbr=0):
            return rules.real_kbps("a.mp3", kbps * 125 * seconds, {0: claimed, 1: seconds, 2: vbr})

        self.assertEqual(mp3(128, 320), 128)
        self.assertIsNone(mp3(320, 320))
        self.assertIsNone(mp3(200, 245, vbr=1))
        self.assertIsNone(mp3(100, 128))            # Nobody takes that for good quality
        self.assertIsNone(mp3(128, 320, seconds=20))
        self.assertIsNone(rules.real_kbps("a.mp3", 1000, {}))
        cd = {1: 300, 4: 44100, 5: 16}
        self.assertEqual(rules.real_kbps("a.flac", 320 * 125 * 300, cd), 320)
        self.assertIsNone(rules.real_kbps("a.flac", 800 * 125 * 300, cd))
        self.assertFalse(rules.is_good_enough("a.flac", 320 * 125 * 300, cd, False, 0))

    def test_titles(self):
        for name in ("03 - Burial - Archangel (Original Mix).flac", "Archangel.mp3", "A1. Archangel.wav",
                     "03-burial-archangel.mp3", "03 Archangel.flac", "burial_-_archangel.mp3"):
            self.assertEqual(rules.track_title("Music\\" + name), "archangel", name)
        self.assertEqual(rules.track_title("x\\01 - 16.flac"), "16")
        self.assertEqual(rules.track_title("x\\4 Hero - Hi-Fi.flac"), "hi fi")
        self.assertNotEqual(rules.track_title("x\\Archangel (Boy 8-Bit Remix).mp3"), "archangel")
        for name in ("Burial - Untrue (2007) [FLAC]", "Untrue", "(2007) Untrue", "Burial - 2007 - Untrue",
                     "Untrue - 2007", "Burial_-_Untrue_FLAC"):
            self.assertEqual(rules.record_title("Music\\" + name), "untrue", name)

    def test_best_picks(self):
        good = {1: 300, 4: 44100, 5: 16}

        def file(username, path, kbps=900, attributes=good, queue=0, speed=100):
            return {"username": username, "path": path, "size": kbps * 125 * 300, "attributes": attributes,
                    "queue": queue, "free": not queue, "speed": speed}

        def album(username, **more):
            return [file(username, f"M\\Burial - Untrue\\{name}.flac", **more)
                    for name in ("01 Untitled", "02 Archangel")]

        def picks(files, wanted, **rules_used):
            found = rules.best_picks(files, wanted.split(), lambda _name: 0, **rules_used)
            return {name: copy["username"] for name, copy in found.items()}

        mp3 = file("quick", "M\\Burial - Archangel.mp3", kbps=320, attributes={0: 320, 1: 300}, speed=900)
        fake = file("fake", "M\\Burial - Archangel.flac", kbps=200, speed=9999)
        other = file("other", "M\\Burial Archangel mixtape\\Someone - Else.flac", speed=9999)
        files = [mp3, fake, other, *album("slow", speed=1), *album("queue", queue=5)]

        self.assertEqual(picks(files, "burial archangel"),
                         {"Best overall": "slow", "Fastest": "quick", "Whole release": "slow"})
        self.assertEqual(picks([mp3], "burial archangel"), {"Best overall": "quick"})
        self.assertEqual(picks([mp3, fake], "burial archangel", lossless_only=True), {})
        self.assertEqual(picks([], "burial"), {})

        # One song in two formats, in a folder with 2000 others. It was offered as a whole release once.
        pile = "Music\\Big Pile\\r.hitect - Hoax "
        song = [file("a", pile + "(with Remus) [RCT003].wav"), file("a", pile + "With Remus [r.hitect].aiff")]
        self.assertNotIn("Whole release", picks(song, "r hitect hoax"))
        other = file("a", pile + "(Someone Remix).flac")
        self.assertNotIn("Whole release", picks([*song, other], "r hitect hoax"))
        self.assertNotIn("Whole release", picks([*song, other], "hoax"))
        record = [file("a", f"r.hitect\\RCT003\\{name}.wav") for name in ("1 Hoax", "2 Hoax (Someone Remix)")]
        self.assertIn("Whole release", picks(record, "r hitect hoax"))
        self.assertNotIn("Whole release", picks([file("a", f"Burial\\{number}x.flac") for number in range(101)],
                                                "burial"))

    def test_rest_of_release(self):
        def rest(shown, *names):
            files = [(name, 1, {}) for name in names]
            return len(rules.rest_of_release(files, shown))

        self.assertEqual(rest(["1.mp3", "2.mp3"], "1.mp3", "2.mp3", "3.mp3", "a.jpg", "a.log", "a.cue"), 6)
        self.assertEqual(rest(["1.mp3"], "1.mp3", "2.mp3", "3.mp3", "a.jpg"), 0)
        self.assertEqual(rest(["1.mp3"], "1.mp3", *(f"{number}.jpg" for number in range(100))), 0)


if __name__ == "__main__":
    unittest.main()
