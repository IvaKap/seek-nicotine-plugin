# SPDX-License-Identifier: GPL-3.0-or-later
"""python3 tests/test_lists.py"""
import os
import sys
import unittest

from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "seek"))

import seek_links
import seek_lists

PLAYLIST = "https://www.youtube.com/playlist?list=PL1"


def entry(title, name):
    return f"<entry><title>{title}</title><author><name>{name}</name></author></entry>"


def failure(status):
    error = seek_links.LinkError("the site did not answer")
    error.status = status
    return error


class ListsTest(unittest.TestCase):

    def fails(self, text, *args):
        with self.assertRaises(seek_links.LinkError) as context:
            seek_lists.read(*args)
        self.assertIn(text, str(context.exception))

    def test_playlist_without_a_key(self):
        feed = "<feed><title>Mine</title>" + entry("Burial &amp;amp; Four Tet - Moth (Official Video)", "x") + \
            entry("Moth", "Burial - Topic") + entry("moth", "Burial - Topic") + "</feed>"
        with patch.object(seek_links, "_fetch", return_value=feed.replace("&amp;amp;", "&amp;")):
            result = seek_lists.read(PLAYLIST)
        self.assertEqual([item[0] for item in result["items"]], ["Burial Four Tet Moth", "Burial Moth"])
        self.assertEqual((result["kind"], result["total"]), ("One track", 3))
        with patch.object(seek_links, "_fetch", return_value=entry("A - B", "x") * 15):
            self.assertIsNone(seek_lists.read(PLAYLIST)["total"])       # There may be more

    def test_playlist_with_a_key(self):
        def page(title, channel="x", **more):
            return {"items": [{"snippet": {"title": title, "videoOwnerChannelTitle": channel}}],
                    "pageInfo": {"totalResults": 3}, **more}

        pages = [page("A - One", nextPageToken="t"), page("Deleted video", "", nextPageToken="u"), page("A - Two")]
        with patch.object(seek_links, "_fetch_json", side_effect=pages) as fetch:
            result = seek_lists.read(PLAYLIST, youtube_key="secret")
        self.assertEqual([item[0] for item in result["items"]], ["A One", "A Two"])
        self.assertEqual(result["total"], 3)
        self.assertNotIn("secret", str([call.args[0] for call in fetch.call_args_list]))    # Not in an address

    def test_wantlist(self):
        def page(*records, pages=2):
            return {"pagination": {"pages": pages, "items": 3}, "wants": [
                {"basic_information": {"title": title, "artists": [{"name": name}]}} for name, title in records]}

        answers = [{"username": "me"}, page(("Burial (2)", "Untrue "), ("Various", "Label Sampler 1")),
                   page(("Burial", "Untrue"))]
        with patch.object(seek_links, "_fetch_json", side_effect=answers) as fetch:
            result = seek_lists.read("https://www.discogs.com/mywantlist", discogs_token="t")
        self.assertEqual([item[0] for item in result["items"]], ["Burial Untrue", "Label Sampler 1"])
        self.assertEqual(result["kind"], "Whole release")
        self.assertEqual(fetch.call_count, 3)
        with patch.object(seek_links, "_fetch_json", return_value=page(("A", "B"), pages=1)) as fetch:
            seek_lists.read("https://www.discogs.com/wantlist?user=some%2Fone", discogs_token="t")
        self.assertIn("/users/some%2Fone/wants", fetch.call_args.args[0])

    def test_spanish_titles(self):
        for extra in ("( Video Lyric )", "(Video Oficial)", "[Audio Oficial]"):
            self.assertEqual(seek_links.query_from_title("Arcángel - FN8 " + extra), "Arcángel FN8")

    def test_reasons(self):
        self.fails("not a link", "burial untrue")
        self.fails("no playlist", "https://youtu.be/x")
        self.fails("Sign in", "https://www.youtube.com/playlist?list=LL")
        self.fails("mixes", "https://www.youtube.com/watch?v=x&list=RDx")
        self.fails("not a wantlist", "https://www.discogs.com/release/1-A-B", "t")
        self.fails("free", "https://www.discogs.com/mywantlist")
        with patch.object(seek_links, "_fetch", side_effect=failure(404)):
            self.fails("private", PLAYLIST)
            self.fails("does not know the user someone", "https://www.discogs.com/user/someone", "t")
        with patch.object(seek_links, "_fetch", side_effect=failure(403)):
            self.fails("API key", PLAYLIST, "", "k")
            self.fails("private", "https://www.discogs.com/wantlist?user=a", "t")
        with patch.object(seek_links, "_fetch", side_effect=failure(401)):
            self.fails("token", "https://www.discogs.com/mywantlist", "t")
        with patch.object(seek_links, "_fetch", return_value="<feed></feed>"):
            self.fails("nothing", PLAYLIST)


if __name__ == "__main__":
    unittest.main()
