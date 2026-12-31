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
import faulthandler, json, os, sys, traceback
from unittest.mock import patch
from pynicotine.core import core
from pynicotine.events import events
from pynicotine.pluginsystem import BasePlugin

HOME = os.environ["SEEK_TEST_HOME"]
report = {"steps": [], "problems": []}
faulthandler.dump_traceback_later(60)       # Says where it hangs, if it does


class Plugin(BasePlugin):

    def loaded_notification(self):
        self.steps = [(4, self.look), (1, self.search), (3, self.results), (1, self.windows), (1, self.columns),
                      (1, self.spectrum), (1, self.bigger), (2, self.bigger_picture), (1, self.trash),
                      (1, self.update), (1, self.moved), (1, self.clear_moved),
                      (1, self.compact), (1, self.not_compact), (1, self.leave)]
        self.tries = 20
        self.next_step()

    def next_step(self):
        if self.steps:
            delay, step = self.steps.pop(0)
            events.schedule(delay=delay, callback=self.safely(step))

    def safely(self, step):
        def call(*_args):
            try:
                step()
                report["steps"].append(step.__name__)
            except Exception:
                if step in (self.bigger, self.bigger_picture) and self.tries:
                    self.tries -= 1     # A slow computer needs a moment to show a window
                    self.steps.insert(0, (0.5, step))
                else:
                    report["problems"].append(traceback.format_exc())
            self.next_step()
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
        importer = self.seek.ui.review.importer
        assert importer is not None
        importer.on_sign_in()       # Without a client ID it says where to get one, with a link that works
        assert f'<a href="{sys.modules["seek_links"].KEYS_GUIDE}">' in importer.message.get_label()
        importer.say(f"See {sys.modules['seek_links'].KEYS_GUIDE}.")
        assert 'keys.md"' in importer.message.get_label(), importer.message.get_label()

    def columns(self):
        """A column that has been last gets its width back, and stays that way for the last one."""
        for page in (self.window.downloads, self.window.uploads, self.window.search.pages[self.token]):
            view = page.tree_view.widget
            old = view.get_columns()
            column = [column for column in old if column.id == "size"][0]
            before = old[old.index(column) - 1]
            column.set_fixed_width(171)
            view.move_column_after(column, old[-1])
            assert column.get_fixed_width() == 171, column.get_fixed_width()
            view.move_column_after(column, before)
            assert [c.id for c in view.get_columns()] == [c.id for c in old]
            assert column.get_fixed_width() == 171, column.get_fixed_width()
            assert column.get_resizable()

    def spectrum(self):
        """Opens the window of a checked file and makes it bigger."""
        spectrum = sys.modules["seek_spectrum"]
        key = self.seek.key("anna", "x\\\\Tone.flac")
        self.seek.results[key] = {"level": "good", "short": "full range", "text": "Fine.", "nyquist": 22050}
        os.makedirs(os.path.dirname(self.seek.picture_path(key)), exist_ok=True)
        with open(self.seek.picture_path(key), "wb") as handle:
            handle.write(spectrum._picture([[i + 1 for i in range(2048)]] * spectrum.WINDOWS, None, 22050))
        self.seek.ui.show("anna", "x\\\\Tone.flac")
        self.dialog = self.seek.ui.dialogs[key]
        self._check_again(key)

    def _check_again(self, key):
        """A picture from an older version is drawn again, but only when the file is still there."""
        from types import SimpleNamespace
        transfer = SimpleNamespace(username="anna", virtual_path="x\\\\Tone.flac", size=1, folder_path="")
        asked = []
        with (patch.object(self.window.downloads, "selected_transfers", [transfer]),
              patch.object(self.seek, "check", lambda *args: asked.append(args[-1]))):
            for height, exists, expected in ((360, False, []), (360, True, ["/Tone.flac"]),
                                             (720, True, ["/Tone.flac"])):
                with open(self.seek.picture_path(key), "rb+") as handle:
                    handle.seek(20)
                    handle.write(height.to_bytes(4, "big"))
                with patch.object(type(core.downloads), "get_complete_download_file_path",
                                  lambda *_args: ("/Tone.flac", exists)):
                    self.seek.ui.on_check()
                assert asked == expected, (height, exists, asked)
                assert key not in self.seek.failed

    def _overlay(self):
        from gi.repository import Gtk
        box = self.dialog.box
        children = list(box) if report["gtk"] >= 4 else box.get_children()
        return [child for child in children if isinstance(child, Gtk.Overlay)][0]

    def bigger(self):
        text = self.dialog.box.get_first_child() if report["gtk"] >= 4 else self.dialog.box.get_children()[0]
        assert not text.get_selection_bounds() or not any(text.get_selection_bounds()[-2:]), "the text is selected"
        self.size = (self._overlay().get_allocated_width(), self._overlay().get_allocated_height())
        assert min(self.size) > 100, self.size
        window = self.dialog.window
        assert window.get_resizable()
        size = (self.size[0] + 236, self.size[1] + 350)
        if report["gtk"] >= 4:
            # On Windows, a program can only choose the size of a window that is not on the screen yet
            window.set_visible(False)
            window.set_default_size(*size)
            window.present()
        else:
            window.resize(*size)

    def bigger_picture(self):
        from gi.repository import Gtk
        overlay = self._overlay()
        width, height = overlay.get_allocated_width(), overlay.get_allocated_height()
        assert width > self.size[0] + 50 and height > self.size[1] + 50, (self.size, width, height)
        children = list(overlay) if report["gtk"] >= 4 else overlay.get_children()
        marks = [child for child in children if isinstance(child, Gtk.Label)]
        assert len(marks) == 4, marks
        for mark in marks:
            hz = int(mark.get_text().split()[0]) * 1000
            top = mark.translate_coordinates(overlay, 0, 0)[-1]
            middle = top + mark.get_allocated_height() / 2
            assert abs(middle - height * (1 - hz / 22050)) < 3, (hz, middle, height)
        self.dialog.window.close()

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

    def moved(self):
        """Files that Seek has moved are still found in the list, under their new folder."""
        self.window.change_main_page(self.window.downloads_page)
        self.old, self.new = os.path.join(HOME, "old"), os.path.join(HOME, "new")
        for name in ("One", "Two"):
            core.downloads.enqueue_download("deja", f"x\\\\{name}.flac", folder_path=self.old, size=1)
            transfer = core.downloads.transfers[f"dejax\\\\{name}.flac"]
            transfer.status = "Finished"
            events.emit("update-download", transfer)
        assert self.window.downloads.grouping_mode == "folder_grouping", self.window.downloads.grouping_mode
        sys.modules["seek_downloads"].set_folder(core.downloads.transfers["dejax\\\\One.flac"], self.new)

    def clear_moved(self):
        page = self.window.downloads
        assert sum(len(files) for _row, files in page.paths.values()) == 2, page.paths
        # Moved while the tab is not open
        self.window.change_main_page(self.window.search_page)
        sys.modules["seek_downloads"].set_folder(core.downloads.transfers["dejax\\\\Two.flac"], self.new)
        page.on_clear_finished_filtered()
        assert not core.downloads.transfers, core.downloads.transfers
        assert not page.paths, page.paths

    def _look_of_downloads(self):
        """The columns that show, how high the rows are, and what the cells of the first file say."""
        page = self.window.downloads
        view, model = page.tree_view.widget, page.tree_view.widget.get_model()
        heights, cells = set(), {}
        def look(model, path, iterator):
            heights.add(view.get_background_area(path, None).height)
            transfer = page.tree_view.get_row_value(iterator, "transfer_data")
            for column in view.get_columns():
                column.cell_set_cell_data(model, iterator, False, False)
                cell = column.get_cells()[0]
                if transfer.virtual_path == "x\\\\1.flac" and column.id in {"filename", "status", "size", "percent"}:
                    kind = "value" if column.id == "percent" else "text"
                    cells[column.id] = cell.get_visible() and cell.get_property(kind)
        model.foreach(look)
        return [column.id for column in view.get_columns() if column.get_visible()], heights, cells

    def compact(self):
        """Users, folders and files share a column, and every row is as high as the next."""
        self.window.change_main_page(self.window.downloads_page)
        for number, (status, done) in enumerate((("Finished", 9), ("Transferring", 4), ("Queued", 0)), start=1):
            core.downloads.enqueue_download("eve", f"x\\\\{number}.flac", folder_path=self.old, size=9 * 1024 * 1024)
            transfer = core.downloads.transfers[f"evex\\\\{number}.flac"]
            transfer.status, transfer.current_byte_offset = status, done * 1024 * 1024
            events.emit("update-download", transfer)
        columns, heights, cells = self._look_of_downloads()
        assert columns == ["filename", "status", "percent", "size", "speed", "time_left"], columns
        assert len(heights) == 1, heights
        assert cells == {"filename": "1.flac", "status": "Finished", "size": "9 MiB", "percent": False}, cells
        short_size = sys.modules["seek_compact"].short_size
        assert short_size("15.4 MiB / 36.7 MiB") == "15.4 / 36.7 MiB"
        assert short_size("900 KiB / 1.2 GiB") == "900 KiB / 1.2 GiB"
        assert short_size("0 B / 37.7 MiB", False) == "37.7 MiB"
        assert short_size("31 MiB") == "31 MiB"

    def _is_remembered(self):
        """Nicotine+ remembers its own columns, whatever Seek does with them."""
        from pynicotine.config import config
        everything = ["user", "path", "file_type", "filename", "status", "queue_position", "percent", "size", "speed",
                      "time_elapsed", "time_left"]
        saved = config.sections["columns"]["download"]
        assert list(saved) == everything and all(column["visible"] for column in saved.values()), saved
        return everything

    def not_compact(self):
        """Switched off, the list is the one of Nicotine+ again."""
        everything = self._is_remembered()
        self.seek.settings["compact_downloads"] = False
        self.seek.ui.redraw_downloads()
        columns, heights, cells = self._look_of_downloads()
        assert columns == self._is_remembered() == everything, columns
        assert len(heights) == 1, heights
        assert cells["percent"] == 100 and cells["filename"] == "1.flac", cells
        self.seek.settings["compact_downloads"] = True      # To be undone by switching the plugin off
        self.seek.ui.redraw_downloads()

    def leave(self):
        try:
            core.pluginhandler.disable_plugin("seek")
            assert "seek" not in self.window.tabs
            assert self._look_of_downloads()[0] == self._is_remembered(), self._look_of_downloads()
        except Exception:       # Nicotine+ has to quit all the same, or nobody gets to see the report
            report["problems"].append(traceback.format_exc())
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

        try:
            result = subprocess.run(
                [sys.executable, "-c", "import sys; from pynicotine import run; sys.exit(run())", "--isolated",
                 f"--config={os.path.join(home, 'config')}", f"--user-data={os.path.join(home, 'data')}"],
                env={**os.environ, "SEEK_TEST_HOME": home}, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, timeout=90, check=False)
        except subprocess.TimeoutExpired as error:
            self.fail("Nicotine+ did not quit\n" + (error.stdout or b"").decode("utf-8", "replace")[-6000:])

        log = result.stdout.decode("utf-8", "replace")

        self.assertTrue(os.path.exists(os.path.join(home, "report.json")), log[-6000:])

        with open(os.path.join(home, "report.json"), encoding="utf-8") as handle:
            report = json.load(handle)

        print("GTK", report.get("gtk"), "did", ", ".join(report["steps"]))

        if report["problems"]:
            self.fail("\n".join((*report["problems"], log[-6000:])))

        self.assertNotIn("Seek: Something went wrong", log)
        self.assertNotIn("Seek: Could not", log)
        self.assertEqual(result.returncode, 0, log[-6000:])


if __name__ == "__main__":
    unittest.main()
