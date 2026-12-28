# SPDX-License-Identifier: GPL-3.0-or-later
"""python3 tests/test_catalogues.py"""
import json
import html
import os
import sys
import tempfile
import unittest

from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "seek"))

import seek_links
import seek_lists
import seek_music


def grid(link, title, artist=""):
    artist = f'<br><span class="artist-override">\n {artist} </span>' if artist else ""
    return f'<li data-item-id="album-1" class="music-grid-item square"><a href="{link}"><p class="title">\n{title} ' \
           f'{artist}</p></a></li>'


class CataloguesTest(unittest.TestCase):

    def fails(self, text, *args):
        with self.assertRaises(seek_links.LinkError) as context:
            seek_lists.catalogue(*args)
        self.assertIn(text, str(context.exception))

    def test_bandcamp(self):
        rest = json.dumps([{"artist": "Three", "title": "C", "page_url": "https://three.bandcamp.com/album/c?label=1"},
                           {"artist": "One", "title": "A & B", "page_url": "/album/a"}])
        page = 'bcbits.com <meta property="og:site_name" content="The Label">' + \
            grid("/album/a?x=1", "A &amp; B", "One") + grid("/album/ten", "Ten Years") + \
            grid("https://two.bandcamp.com/track/b", "B", "Two") + \
            f'<ol data-client-items="{html.escape(rest)}">'
        with patch.object(seek_links, "_fetch", return_value=page) as fetch:
            found = seek_lists.catalogue("https://label.bandcamp.com/album/whatever")
        self.assertEqual(fetch.call_args.args[0], "https://label.bandcamp.com/music")
        self.assertEqual(found["name"], "The Label")
        self.assertEqual([release["query"] for release in found["releases"]],
                         ["One A B", "Ten Years", "Two B", "Three C"])
        self.assertEqual(found["releases"][3]["url"], "https://three.bandcamp.com/album/c")

    def test_bandcamp_artist(self):
        page = 'bcbits.com <meta property="og:site_name" content="Burial">' + grid("/a", "Untrue") + \
            grid("/b", "Burial (S/T)") + grid("/c", "Moth", "Four Tet")
        with patch.object(seek_links, "_fetch", return_value=page):
            found = seek_lists.catalogue("https://burial.bandcamp.com")
        self.assertEqual([release["query"] for release in found["releases"]],
                         ["Burial Untrue", "Burial", "Four Tet Moth"])
        single = 'bcbits.com <meta property="og:title" content="Only One, by Someone">'
        with patch.object(seek_links, "_fetch", return_value=single):
            found = seek_lists.catalogue("https://someone.bandcamp.com")
        self.assertEqual(found["releases"][0]["query"], "Someone Only One")
        with patch.object(seek_links, "_fetch", return_value="<html>"):
            self.fails("not a Bandcamp", "https://example.com/")

    def test_discogs(self):
        def item(number, artist, title, year, **more):
            return {"id": number, "artist": artist, "title": title, "year": year, **more}

        answers = [{"name": "Hyperdub (2)"},
                   {"pagination": {"pages": 2, "items": 3}, "releases": [
                       item(1, "Burial (2)", "Untrue", 2013, catno="HDB 1"), item(2, "Various", "10.1", 0)]},
                   {"pagination": {"pages": 2, "items": 3}, "releases": [item(3, "Burial*", "Untrue", 2007)]}]
        with patch.object(seek_links, "_fetch_json", side_effect=answers):
            found = seek_lists.catalogue("https://www.discogs.com/label/5-Hyperdub", "token")
        self.assertEqual((found["name"], found["complete"]), ("Hyperdub", True))
        self.assertEqual([(release["query"], release["year"]) for release in found["releases"]],
                         [("Burial Untrue", 2007), ("10.1", None)])
        answers = [{"name": "Burial"}, {"pagination": {"pages": 1, "items": 2}, "releases": [
            item(1, "Burial", "Untrue", 2007, role="Main", type="master"), item(2, "X", "Y", 1, role="Appearance")]}]
        with patch.object(seek_links, "_fetch_json", side_effect=answers):
            found = seek_lists.catalogue("https://www.discogs.com/artist/7-Burial", "token")
        self.assertEqual([release["url"] for release in found["releases"]], ["https://www.discogs.com/master/1"])

    def test_reasons(self):
        self.fails("Bandcamp or Discogs", "burial")
        self.fails("Bandcamp or Discogs", "https://www.youtube.com/watch?v=x")
        self.fails("not a label", "https://www.discogs.com/release/1", "token")
        self.fails("free", "https://www.discogs.com/label/1")

    def test_what_is_there(self):
        music = seek_music.Music()
        for path in ("Burial\\Burial - Untrue (2007) [FLAC]", "Music/Burial/2006 - Burial", "x/Digit - Red Shape.flac",
                     "Compilations/VA - Hyperdub 10.1", "Kode9/Memories Of The Future", "x/Shell Of Light"):
            music.add(path)
        for artist, title in (("Burial", "Untrue"), ("Burial", "Untrue (Reissue)"), ("Burial", "Burial"),
                              ("Digit", "Red Shape EP"), ("Various", "Hyperdub 10.1"),
                              ("Kode9", "Memories of the Future")):
            self.assertTrue(music.has(artist, title), title)
        for artist, title in (("Burial", "Rival Dealer"), ("Zomby", "Untrue"), ("Digit", "Digit"), ("", "Untrue"),
                              ("Kode9", "Future"[:3]), ("Burial", "")):
            self.assertFalse(music.has(artist, title), title)

    def test_music_folder(self):
        with tempfile.TemporaryDirectory() as folder:
            os.makedirs(os.path.join(folder, "Burial", "Untrue"))
            os.makedirs(os.path.join(folder, "Burial", "Rival Dealer"))
            for name in ("Untrue/01 Untitled.flac", "Rival Dealer/cover.jpg"):
                with open(os.path.join(folder, "Burial", name), "w", encoding="utf-8"):
                    pass
            music = seek_music.Music()
            music.add_folder(folder)
        self.assertTrue(music.has("Burial", "Untrue"))
        self.assertFalse(music.has("Burial", "Rival Dealer"))       # An empty folder is not a record


if __name__ == "__main__":
    unittest.main()
