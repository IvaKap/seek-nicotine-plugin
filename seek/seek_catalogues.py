# SPDX-FileCopyrightText: 2026 Seek contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""The Catalogues page of the Seek tab: everything by a label or artist, and what of it is missing."""

import time

from gi.repository import Gtk, Pango

from pynicotine.core import core
from pynicotine.utils import open_uri

import seek_links
import seek_lists
import seek_music
import seek_rules
import seek_ui

from seek_ui import add

HELP = ("Paste the address of a label or artist page on Bandcamp or Discogs at the top. Seek lists everything on it, "
        "and what you do not have yet.")
OWNED, WISHED, NEW = "You have it", "On your wishlist", "New"


class Catalogues:

    URL, QUERY, ARTIST, TITLE, YEAR, DETAIL, STATE = range(7)

    def __init__(self, review):

        self.review = review
        self.plugin = plugin = review.plugin
        self.data = plugin._load("catalogues.json") or {}   # address: name, releases, new
        self.music = None           # What is there already. Read when somebody first looks.
        self.is_reading_music = False
        self.is_updating = False
        self.shown = None

        # At the top of the window
        self.entry = Gtk.Entry(placeholder_text="Bandcamp or Discogs address of a label or artist", hexpand=True,
                               width_chars=20, max_width_chars=60, visible=True)
        self.entry.connect("activate", plugin.safely(self.on_add))
        self.toolbar = Gtk.Box(spacing=6, hexpand=True, visible=False)
        add(self.toolbar, self.entry, self._button("_Add", self.on_add))

        # Labels and artists
        self.names = Gtk.ListStore(str, str, str)
        self.name_view = Gtk.TreeView(model=self.names, visible=True)
        self._add_column(self.name_view, "Label or artist", 1, 150, expand=True)
        self._add_column(self.name_view, "Missing", 2, 100)
        self.name_view.get_selection().connect("changed", plugin.safely(self.on_name))

        # Their releases
        self.store = Gtk.ListStore(*[str] * 7)
        self.view = Gtk.TreeView(model=self.store, visible=True)
        self.view.get_selection().set_mode(Gtk.SelectionMode.MULTIPLE)
        self.view.get_selection().connect("changed", plugin.safely(self.on_release))
        self.view.connect("row-activated", plugin.safely(self.on_search))

        for title, column_id, width in (("Artist", self.ARTIST, 180), ("Title", self.TITLE, 260),
                                        ("Year", self.YEAR, 60), ("Details", self.DETAIL, 170),
                                        ("Status", self.STATE, 130)):
            self._add_column(self.view, title, column_id, width, expand=column_id == self.TITLE, sort=True)

        self.missing_only = Gtk.CheckButton(label="Only what I do not have", visible=True)
        self.missing_only.connect("toggled", plugin.safely(self.on_filter))
        self.wish_button = self._button("Add to _Wishlist", self.on_wish)
        self.wish_button.get_style_context().add_class("suggested-action")
        self.search_button = self._button("_Search", self.on_search)
        self.page_button = self._button("Open _Page", self.on_page)
        self.release_buttons = Gtk.Box(spacing=6, margin_top=6, margin_bottom=6, margin_start=6, margin_end=6,
                                       visible=True)
        self.refresh_button = self._button("Look for _New Releases", self.on_refresh)
        self.remove_button = self._button("Re_move", self.on_remove)
        add(self.release_buttons, self.wish_button, self.search_button, self.page_button, self.missing_only)

        self.message = Gtk.Label(label=HELP, wrap=True, xalign=0, selectable=True, margin_top=6, margin_bottom=6,
                                 margin_start=12, margin_end=12, visible=True)

        right = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True, visible=True)
        add(right, review._scrolled(self.view, vexpand=True), Gtk.Separator(visible=True), self.release_buttons)
        name_buttons = Gtk.Box(spacing=6, margin_top=6, margin_bottom=6, margin_start=6, margin_end=6, visible=True)
        add(name_buttons, self.refresh_button, self.remove_button)
        names = review._scrolled(self.name_view, vexpand=True)
        names.set_hexpand(False)
        names.set_size_request(270, -1)
        left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, visible=True)
        add(left, names, Gtk.Separator(visible=True), name_buttons)
        lists = Gtk.Box(visible=True)
        add(lists, left, Gtk.Separator(orientation=Gtk.Orientation.VERTICAL, visible=True), right)

        self.content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, visible=True)
        add(self.content, self.message, Gtk.Separator(visible=True), lists)
        self.fill_names()

    def _button(self, text, function):
        button = Gtk.Button(label=text, use_underline=True, visible=True)
        button.connect("clicked", self.plugin.safely(function))
        return button

    @staticmethod
    def _add_column(view, title, column_id, width, expand=False, sort=False):

        column = Gtk.TreeViewColumn(title, Gtk.CellRendererText(ellipsize=Pango.EllipsizeMode.END, ypad=4),
                                    text=column_id)
        column.set_resizable(True)
        column.set_fixed_width(width)
        column.set_expand(expand)

        if sort:
            column.set_sort_column_id(column_id)

        view.append_column(column)

    # What is there already #

    def show(self):
        """Somebody opened this page."""

        self.entry.grab_focus()

        if self.music is None and not self.is_reading_music:
            self.read_music()

    def read_music(self):

        self.is_reading_music = True
        folder = self.plugin.settings["music_folder"]
        paths = [f"{transfer.folder_path}/{transfer.virtual_path.rpartition(chr(92))[2]}"
                 for transfer in core.downloads.transfers.values() if transfer.status == "Finished"]
        own_folders = [folder, core.downloads.get_default_download_folder()]

        for name in ("public_streams", "buddy_streams", "trusted_streams"):
            try:
                paths += list(core.shares.share_dbs[name].keys())
            except Exception:       # Closed while Nicotine+ is scanning
                pass

        def read():
            music = seek_music.Music()

            for path in paths:
                music.add(path)

            for path in own_folders:
                if path:
                    music.add_folder(path)

            return music

        self.plugin.in_background(read, self.on_music)

    def on_music(self, music, error):

        self.is_reading_music = False

        if error is not None:
            self.plugin.log("Could not look through your music: %s", error)

        self.music = music or seek_music.Music()
        self.fill_names()

    def state(self, catalogue, release, wishes):

        if self.music is not None and self.music.has(release["artist"], release["title"]):
            return OWNED

        if seek_links._key(release["query"]) in wishes:
            return WISHED

        return NEW if release["url"] in catalogue.get("new", ()) else ""

    def _wishes(self):
        return {seek_links._key(wish) for wish in self.plugin.wishes.names()}

    # Lists #

    def selected_name(self):
        model, iterator = self.name_view.get_selection().get_selected()
        return None if iterator is None else model[iterator][0]

    def fill_names(self, select=None):

        select = select or self.selected_name()
        wishes = self._wishes()
        self.is_updating = True
        self.names.clear()
        chosen = None

        for url, catalogue in sorted(self.data.items(), key=lambda item: item[1]["name"].casefold()):
            states = [self.state(catalogue, release, wishes) for release in catalogue["releases"]]
            missing = "" if self.music is None else f"{len(states) - states.count(OWNED)} of {len(states)}"
            iterator = self.names.append([url, catalogue["name"], missing])

            if url == select or chosen is None:
                chosen = iterator

        if chosen is not None:
            self.name_view.get_selection().select_iter(chosen)

        self.is_updating = False
        self.fill_releases()

    def fill_releases(self):

        url = self.selected_name()
        catalogue = self.data.get(url)
        wishes = self._wishes()
        self.is_updating = True
        self.view.set_model(None)       # Much faster while filling a list of thousands
        self.store.clear()

        for release in catalogue["releases"] if catalogue else ():
            state = self.state(catalogue, release, wishes)

            if state != OWNED or not self.missing_only.get_active():
                self.store.append([release["url"], release["query"], release["artist"], release["title"],
                                   str(release["year"] or ""), release["detail"], state])

        self.view.set_model(self.store)
        self.is_updating = False
        self.shown = (url, wishes)
        self.refresh_button.set_sensitive(catalogue is not None)
        self.remove_button.set_sensitive(catalogue is not None)
        self.on_release()

    def refresh(self):
        """The wishlist may have changed."""

        wishes = self._wishes()

        if self.shown is None or self.shown[1] == wishes or self.shown[0] not in self.data:
            return

        catalogue = self.data[self.shown[0]]
        releases = {release["url"]: release for release in catalogue["releases"]}
        self.shown = (self.shown[0], wishes)

        for row in self.store:
            row[self.STATE] = self.state(catalogue, releases[row[self.URL]], wishes)

    def on_name(self, *_args):
        if not self.is_updating:
            self.fill_releases()

    def on_filter(self, *_args):
        self.fill_releases()

    def selected(self):
        model, paths = self.view.get_selection().get_selected_rows()
        return [model[path] for path in paths]

    def on_release(self, *_args):

        if not self.is_updating:
            count = self.view.get_selection().count_selected_rows()
            self.wish_button.set_sensitive(count > 0)
            self.search_button.set_sensitive(count == 1)
            self.page_button.set_sensitive(count == 1)

    # Choices #

    def on_add(self, *_args):

        url = self.entry.get_text().strip()

        if url:
            self.read(url)

    def on_refresh(self, *_args):

        url = self.selected_name()

        if url:
            self.read(url)
            self.read_music()       # There may be more of that too

    def read(self, url):

        token = self.plugin.settings["discogs_token"]
        self.message.set_text("Reading everything on that page…")
        self.plugin.in_background(lambda: seek_lists.catalogue(url, token),
                                  lambda result, error: self.on_answer(url, result, error))

    def on_answer(self, link, result, error):

        if self.plugin.ui is None or self.plugin.ui.review is not self.review:
            return      # Switched off in the meantime

        if error is not None:
            self.message.set_text(f"That did not work: {error}.")
            return

        if self.entry.get_text().strip() == link:
            self.entry.set_text("")

        url = result.pop("url")
        before = self.data.get(url)
        total = len(result["releases"])
        text = f"{result['name']}: {total} release{'' if total == 1 else 's'}."

        if before is not None:
            known = {release["url"] for release in before["releases"]}
            result["new"] = [release["url"] for release in result["releases"] if release["url"] not in known]
            text += f" {len(result['new']) or 'None'} new since {before['read']}."

        if not result["complete"]:
            text += " There are more, but Seek only reads the first few thousand."

        result["read"] = time.strftime("%Y-%m-%d")
        self.data[url] = result
        self.plugin._save("catalogues.json", self.data)
        self.message.set_text(text)
        self.fill_names(select=url)

    def on_remove(self, *_args):

        catalogue = self.data.pop(self.selected_name(), None)

        if catalogue is not None:
            self.plugin._save("catalogues.json", self.data)
            self.message.set_text(f"Removed {catalogue['name']}. Paste its address again to get it back.")
            self.fill_names()

    def on_wish(self, *_args):

        added = self.plugin.wishes.add([row[self.QUERY] for row in self.selected() if row[self.QUERY]],
                                       seek_rules.RELEASE)
        self.message.set_text(f"Added {added} to your wishlist." if added else "Your wishlist has that already.")
        self.review.refresh()

    def on_search(self, *_args):

        rows = self.selected()

        if len(rows) == 1 and rows[0][self.QUERY]:
            core.search.do_search(rows[0][self.QUERY], "global")

    def on_page(self, *_args):
        for row in self.selected()[:1]:
            open_uri(row[self.URL])
