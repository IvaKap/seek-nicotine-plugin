# SPDX-License-Identifier: GPL-3.0-or-later
"""python3 tests/test_update.py (asks GitHub nothing)"""
import hashlib
import io
import os
import sys
import tempfile
import unittest
import zipfile

from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "seek"))

import seek_links
import seek_update

HASH = "a" * 64


def release(version, digest="sha256:" + HASH, **more):
    return {"tag_name": "v" + version, "assets": [{
        "browser_download_url": f"{seek_update.RELEASES}/download/v{version}/seek-{version}.zip",
        "digest": digest}], **more}


class UpdateTest(unittest.TestCase):

    def find(self, current, *releases):
        with patch.object(seek_links, "_fetch_json", return_value=list(releases)):
            found = seek_update.find(current)
        return found and found["version"]

    def test_find(self):
        self.assertEqual(self.find("0.9.1", release("0.9.0"), release("0.10.0"), release("0.9.2")), "0.10.0")
        self.assertIsNone(self.find("0.10.0", release("0.10.0"), release("0.9.2")))
        self.assertIsNone(self.find("0.1", release("0.2", draft=True), release("0.3", digest=None), {"tag_name": "x"}))
        elsewhere = release("0.2")
        elsewhere["assets"][0]["browser_download_url"] = "https://example.com/seek-0.2.zip"
        self.assertIsNone(self.find("0.1", elsewhere))

    def test_install(self):
        with tempfile.TemporaryDirectory() as home:
            folder, workspace = os.path.join(home, "plugins", "seek"), os.path.join(home, "data", "update")
            os.makedirs(folder)
            os.makedirs(workspace)
            for name in ("PLUGININFO", "gone.py"):
                with open(os.path.join(folder, name), "w", encoding="utf-8") as handle:
                    handle.write('Version = "0.1"')

            def install(data, digest=None):
                with patch.object(seek_links, "_fetch_bytes", return_value=data):
                    seek_update.install({"version": "0.2", "url": "", "sha256":
                                         digest or hashlib.sha256(data).hexdigest()}, folder, workspace)

            info = 'Version = "0.2"\n'
            good = self.good(info)
            for data, digest in ((good, HASH), (b"nothing", None), (self.good('Version = "0.3"'), None),
                                 (self.good(info, "seek/../../x.py"), None), (self.good(info, "other/x.py"), None)):
                with self.assertRaises(seek_update.UpdateError):
                    install(data, digest)
                self.assertEqual(sorted(os.listdir(folder)), ["PLUGININFO", "gone.py"])
                self.assertEqual(seek_update.current_version(folder), "0.1")

            install(good)
            self.assertEqual(seek_update.current_version(folder), "0.2")
            self.assertEqual(sorted(os.listdir(folder)), ["PLUGININFO", "__init__.py"])
            self.assertEqual(os.listdir(workspace), ["previous"])
            self.assertEqual(seek_update.current_version(os.path.join(workspace, "previous")), "0.1")

            os.makedirs(os.path.join(home, "plugins", ".git"))
            with self.assertRaisesRegex(seek_update.UpdateError, "Git"):
                install(good)

    @staticmethod
    def good(info, *more):
        data = io.BytesIO()
        with zipfile.ZipFile(data, "w") as handle:
            for name, text in (("seek/PLUGININFO", info), ("seek/__init__.py", ""), *((name, "") for name in more)):
                handle.writestr(name, text)
        return data.getvalue()


if __name__ == "__main__":
    unittest.main()
