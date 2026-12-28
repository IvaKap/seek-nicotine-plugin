# SPDX-License-Identifier: GPL-3.0-or-later
"""Opens a real Nicotine+ window, offline and with its own settings, and uses Seek in it.

Needs the Nicotine+ source code, GTK and a screen: PYTHONPATH=/path/to/nicotine-plus python3 tests/test_window.py
"""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

FOLDER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "seek")

DRIVER = '''
import json, os, sys, traceback
from pynicotine.core import core
from pynicotine.events import events
from pynicotine.pluginsystem import BasePlugin

HOME = os.environ["SEEK_TEST_HOME"]
report = {"steps": [], "problems": []}


class Plugin(BasePlugin):

    def loaded_notification(self):
        for delay, step in ((4, self.look), (5, self.search), (8, self.results), (9, self.windows), (11, self.trash),
                            (12, self.update), (14, self.leave)):
            events.schedule(delay=delay, callback=self.safely(step))

    def safely(self, step):
        def call(*_args):
            try:
                step()
                report["steps"].append(step.__name__)
            except Exception:
                report["problems"].append(traceback.format_exc())
        return call

    @property
    def seek(self):
        return core.pluginhandler.enabled_plugins["seek"]

    def look(self):
        from gi.repository import Gtk
        report["gtk"] = Gtk.get_major_version()
        self.window = self.seek.ui.window
        assert "seek" in self.window.tabs
        self.window.change_main_page(self.seek.ui.review.page)
        self.seek.ui.review.sections.set_visible_child_name("catalogues")

    def search(self):
        from pynicotine import slskmessages
        core.search.do_search("ona vale", "global")
        self.token = list(core.search.searches)[-1]
        if hasattr(slskmessages, "SEARCH_TOKENS_ALLOWED"):
            slskmessages.SEARCH_TOKENS_ALLOWED.add(self.token)
        msg = slskmessages.FileSearchResponse()
        msg.token, msg.username, msg.addr, msg.privatelist = self.token, "anna", ("127.0.0.1", 1), []
        msg.freeulslots, msg.ulspeed, msg.inqueue = True, 1000000, 0
        msg.list = [(1, "x\\\\Ona Vale - Night Bus.mp3", 12480000, None, {0: 320, 1: 312, 2: 0}),
                    (1, "x\\\\Ona Vale - Last Stop.mp3", 4992000, None, {0: 320, 1: 312, 2: 0})]
        events.emit("file-search-response", msg)

    def results(self):
        self.window.change_main_page(self.window.search_page)
        page = self.window.search.pages[self.token]
        assert page.num_results_found == 2, page.num_results_found
        assert self.seek.ui.search_pages, "Seek is not in the search tab"

    def windows(self):
        self.seek.ui.review.on_import()
        assert self.seek.ui.review.importer is not None

    def trash(self):
        path = os.path.join(os.path.expanduser("~"), "seek-test-for-the-trash.txt")
        with open(path, "w") as handle:
            handle.write("Seek made this to test the trash")
        sys.modules["seek_wishes"].move_to_trash(path)
        assert not os.path.exists(path)

    def update(self):
        self.seek.settings["check_updates"] = True
        self.seek.update = {"checked": 9e12, "found": {"version": "99.0", "url": "", "sha256": ""}}
        self.seek.ui.refresh()
        assert self.seek.ui.review.notice.get_visible()

    def leave(self):
        core.pluginhandler.disable_plugin("seek")
        assert "seek" not in self.window.tabs
        with open(os.path.join(HOME, "report.json"), "w") as handle:
            json.dump(report, handle)
        core.quit()
'''


@unittest.skipUnless(importlib.util.find_spec("gi") and importlib.util.find_spec("pynicotine"), "needs GTK")
class WindowTest(unittest.TestCase):

    def test_window(self):
        home = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, home, ignore_errors=True)
        plugins = os.path.join(home, "data", "plugins")
        shutil.copytree(FOLDER, os.path.join(plugins, "seek"))
        os.makedirs(os.path.join(plugins, "driver"))

        for path, text in (
            (os.path.join(plugins, "driver", "PLUGININFO"), 'Version = "1"\nAuthors = []\nName = "Driver"\nDescription = ""'),
            (os.path.join(plugins, "driver", "__init__.py"), DRIVER),
            (os.path.join(home, "config"),
             "[server]\nauto_connect_startup = False\nserver = ('127.0.0.1', 1)\nlogin = x\npassw = x\n"
             "autosearch = ['Ona Vale Night Bus']\n"
             f"[transfers]\ndownloaddir = {os.path.join(home, 'downloads')}\n"
             "[plugins]\nenable = True\nenabled = ['core_commands', 'seek', 'driver']\n"
             "seek = {'check_updates': False}\n")
        ):
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(text)

        result = subprocess.run(
            [sys.executable, "-c", "import sys; from pynicotine import run; sys.exit(run())", "--isolated",
             f"--config={os.path.join(home, 'config')}", f"--user-data={os.path.join(home, 'data')}"],
            env={**os.environ, "SEEK_TEST_HOME": home}, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, timeout=90, check=False)
        log = result.stdout.decode("utf-8", "replace")

        self.assertTrue(os.path.exists(os.path.join(home, "report.json")), log[-6000:])

        with open(os.path.join(home, "report.json"), encoding="utf-8") as handle:
            report = json.load(handle)

        print("GTK", report.get("gtk"), "did", ", ".join(report["steps"]))
        self.assertEqual(report["problems"], [], log[-6000:])
        self.assertNotIn("Seek: Something went wrong", log)
        self.assertNotIn("Seek: Could not", log)
        self.assertEqual(result.returncode, 0, log[-6000:])


if __name__ == "__main__":
    unittest.main()
