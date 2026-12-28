# SPDX-License-Identifier: GPL-3.0-or-later
import os
import sys
import unittest

from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "seek"))
import seek_links as links  # noqa: E402


class Titles(unittest.TestCase):
    CASES = [
        ("Burial - Archangel", "", "Burial Archangel"),
        ("Actress \u2014 Hubble", "", "Actress Hubble"),
        ("Burial - Archangel (Official Video) [HD]", "", "Burial Archangel"),
        ("Caribou - Odessa (Ricardo Villalobos Remix)", "", "Caribou Odessa (Ricardo Villalobos Remix)"),
        ("Burial - Untrue - Archangel", "", "Burial Archangel"),
        ("VA - Sunset Dub (Levon Vincent Remix)", "", "Levon Vincent Sunset Dub (Levon Vincent Remix)"),
        ("Boiler Room - Ben UFO - Live Set", "Boiler Room", "Ben UFO Live Set"),
        ("Archangel", "BurialVEVO", "Burial Archangel"),
        ("Ghost Hardware", "Burial - Topic", "Burial Ghost Hardware"),
        ("Burial - Archangel", "Burial", "Burial Archangel"),
        ("Burial - Archangel [Hyperdub]", "", "Burial Archangel"),
        ("Joy Orbison - Hyph Mngo [Extended Mix]", "", "Joy Orbison Hyph Mngo [Extended Mix]"),
        ("4 Hero - Mr Kirk", "", "4 Hero Mr Kirk"),
        ("01. Burial - Archangel", "", "Burial Archangel"),
        ("Björk - Jóga", "", "Björk Jóga"),
        ('Pangaea "Installation"', "", "Pangaea Installation"),
        ("Artist - -Minus* Track", "", "Artist Minus Track"),
        ("Four Tet - Only Human (feat. Ellie Goulding)", "", "Four Tet Only Human"),
        ("Skepta ft. JME - Shutdown", "", "Skepta Shutdown"),
        ("X - Y ft. Z (Q Remix) [4K Remaster]", "", "X Y (Q Remix)"),
        ("Daft Punk - Aloft Craft", "", "Daft Punk Aloft Craft"),
        ("(Official Video)", "", "(Official Video)"),
        ("-", "", ""),
        ("", "", ""),
    ]

    def test_titles(self):
        for title, channel, expected in self.CASES:
            with self.subTest(title):
                self.assertEqual(links._searchable(links.query_from_title(title, channel)), expected)


class Links(unittest.TestCase):

    def test_only_known_sites_are_links(self):
        for text in ("Aphex Twin - Windowlicker.flac", "https://example.com/album/x", "youtube", "http://[bad",
                     "https://bandcamp.com.evil.test/album/x", "https://notyoutube.com/watch?v=1"):
            self.assertIsNone(links.provider(text), text)

        self.assertEqual(links.provider(" https://youtu.be/abc "), "youtube")
        self.assertEqual(links.provider("https://label.bandcamp.com/album/x"), "bandcamp")
        self.assertEqual(links.provider("https://www.discogs.com/release/1-A-B"), "discogs")

    def test_discogs_needs_no_token_or_network(self):
        with patch.object(links, "_fetch", side_effect=AssertionError):
            self.assertEqual(links.resolve("https://www.discogs.com/release/1-Burial-Untrue"), "Burial Untrue")
            self.assertEqual(links.resolve("https://www.discogs.com/master/1-Bj%C3%B6rk-Post?x=1"), "Björk Post")

    def test_bandcamp_label_page_does_not_repeat_the_artist(self):
        page = ('<script type="application/ld+json">{"@type":"MusicRecording","name":"Burial - Archangel",'
                '"byArtist":{"name":"Burial"}}</script>')
        with patch.object(links, "_fetch", return_value=page):
            self.assertEqual(links.resolve("https://x.bandcamp.com/track/a"), "Burial Archangel")

    def test_bandcamp_page_without_structured_data(self):
        page = '<meta property="og:title" content="Rock &amp; Roll, by Someone">'
        with patch.object(links, "_fetch", return_value=page):
            self.assertEqual(links.resolve("https://x.bandcamp.com/album/a"), "Someone Rock Roll")

    def test_unusable_links_say_why(self):
        for url in ("https://www.youtube.com/playlist?list=PL1", "https://x.bandcamp.com/music",
                    "https://www.discogs.com/artist/1-X", "https://www.discogs.com/release/1"):
            with self.subTest(url), self.assertRaises(links.LinkError):
                links.resolve(url)


if __name__ == "__main__":
    unittest.main()
