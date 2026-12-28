# SPDX-FileCopyrightText: 2026 Seek contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""The Seek tab: every wish, what was found for it, and the choice to keep or reject it."""

import os

from gi.repository import Gtk, Pango

from pynicotine.utils import open_file_path

import seek_catalogues
import seek_rules
import seek_ui
import seek_update

from seek_ui import add

HELP = ("Seek downloads what your wishlist finds, checks the quality, and shows it here. "
        "Nothing reaches your music until you choose Keep.")
NO_WISHES = ("Your wishlist is empty. Open Search Files, click Wishlist, and add what you are looking for, "
             "for example the artist and the title. Every wish then appears here.")


class ReviewTab:

    ID = "seek"
    WISH, FILE, NAME, QUALITY, USER, STATUS, WEIGHT = range(7)

    def __init__(self, plugin, window):

        self.plugin = plugin
        self.window = window
        self.rows = []              # What is in the list, to see whether anything changed
        self.shown = None           # What is in the lower half
        self.problem = None
        self.is_updating = False
        self.importer = None

        # The parts Nicotine+ expects every tab to have
        self.toolbar_start_content = Gtk.Box(spacing=12, hexpand=True, valign=Gtk.Align.CENTER, visible=True)
        self.toolbar_end_content = Gtk.Box(spacing=6, valign=Gtk.Align.CENTER, visible=True)
        self.toolbar = Gtk.Box(visible=False)
        self.page = Gtk.Box(visible=False)
        self.page.id = self.ID

        toolbar_content = Gtk.Box(spacing=6, hexpand=True, margin_top=6, margin_bottom=6, margin_start=6, margin_end=6,
                                  visible=True)
        add(toolbar_content, self.toolbar_start_content, self.toolbar_end_content)
        add(self.toolbar, toolbar_content)

        self.switch = Gtk.Switch(valign=Gtk.Align.CENTER, visible=True)
        self.switch.connect("notify::active", plugin.safely(self.on_switch))
        label = Gtk.Label(label="_Download my wishes automatically", use_underline=True, mnemonic_widget=self.switch,
                          margin_start=6, visible=True)
        self.wish_tools = Gtk.Box(spacing=12, visible=True)
        add(self.wish_tools, self.switch, label)

        button = Gtk.Button(label="_Import…", use_underline=True, visible=True,
                            tooltip_text="Add a YouTube playlist or Discogs wantlist to your wishlist")
        button.connect("clicked", plugin.safely(self.on_import))
        add(self.toolbar_end_content, button)
        self.import_button = button

        self.store = Gtk.TreeStore(str, str, str, str, str, str, int)
        self.view = Gtk.TreeView(model=self.store, visible=True)

        for title, column_id, width in (("Wish", self.NAME, 340), ("Quality", self.QUALITY, 190),
                                        ("User", self.USER, 150), ("Status", self.STATUS, 220)):
            renderer = Gtk.CellRendererText(ellipsize=Pango.EllipsizeMode.END, ypad=4)
            column = Gtk.TreeViewColumn(title, renderer, text=column_id, weight=self.WEIGHT)
            column.set_resizable(True)
            column.set_fixed_width(width)
            column.set_expand(column_id == self.NAME)
            self.view.append_column(column)

        self.view.get_selection().connect("changed", plugin.safely(self.on_select))

        self.details = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_top=12, margin_bottom=12,
                               margin_start=12, margin_end=12, visible=True)

        wishes = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, visible=True)
        add(wishes, self._scrolled(self.view, vexpand=True), Gtk.Separator(visible=True),
            self._scrolled(self.details, propagate=True))
        self.catalogues = seek_catalogues.Catalogues(self)
        self.sections = Gtk.Stack(visible=True)
        self.sections.add_titled(wishes, "wishes", "Wishes")
        self.sections.add_titled(self.catalogues.content, "catalogues", "Catalogues")
        self.sections.connect("notify::visible-child-name", plugin.safely(self.on_section))
        add(self.toolbar_start_content, Gtk.StackSwitcher(stack=self.sections, visible=True), self.wish_tools,
            self.catalogues.toolbar)

        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True, visible=False)
        add(content, self.toolbar, self._notice(), self.sections)
        add(self.page, content)

        window.tabs[self.ID] = self
        window.notebook.append_page(self.page, "Seek", focus_callback=self.on_focus)
        window.notebook.get_tab_label(self.page).set_start_icon_name("starred-symbolic")
        window.notebook.set_tab_reorderable(self.page, True)
        window.set_tab_expand(self.page)
        window.show_tab(self.page)
        self.refresh()

        if plugin.update.pop("installed", None) == plugin.version:
            # Back to where somebody just clicked Update
            plugin._save("update.json", plugin.update)
            self.say_version(f"Seek {plugin.version} is installed.")
            window.change_main_page(self.page)

    # New versions #

    def _notice(self):

        self.notice = Gtk.Box(spacing=6, margin_top=6, margin_bottom=6, margin_start=12, margin_end=6, visible=False)
        self.notice_text = Gtk.Label(xalign=0, wrap=True, hexpand=True, visible=True)
        news = Gtk.Button(label="_What's New", use_underline=True, visible=True)
        news.connect("clicked", self.plugin.safely(self.on_news))
        self.update_button = Gtk.Button(label="_Update", use_underline=True, visible=True)
        self.update_button.get_style_context().add_class("suggested-action")
        self.update_button.connect("clicked", self.plugin.safely(self.on_update))
        add(self.notice, self.notice_text, news, self.update_button)
        return self.notice

    def say_version(self, text, can_update=False):
        self.notice_text.set_text(text)
        self.update_button.set_visible(can_update)
        self.notice.set_visible(True)

    def on_news(self, *_args):
        open_uri(seek_update.RELEASES)

    def on_update(self, *_args):

        self.update_button.set_sensitive(False)
        self.notice_text.set_text("Updating…")
        self.plugin.install_update(self.on_update_failed)

    def on_update_failed(self, error):

        self.update_button.set_sensitive(True)
        self.say_version(f"The update did not work: {error}.", can_update=True)

    @staticmethod
    def _scrolled(child, vexpand=False, propagate=False):

        scrolled = Gtk.ScrolledWindow(vexpand=vexpand, hexpand=True, visible=True)
        scrolled.set_propagate_natural_height(propagate)

        if seek_ui.GTK4:
            scrolled.set_child(child)
        else:
            scrolled.add(child)

        return scrolled

    def detach(self):

        if self.importer is not None:
            self.importer.window.close()

        if self.window.current_page_id == self.ID:
            # Nicotine+ needs the tab it is leaving
            self.window.change_main_page(self.window.search_page)

        self.window.notebook.remove_page(self.page)
        self.window.tabs.pop(self.ID, None)

    def on_section(self, *_args):

        is_wishes = self.sections.get_visible_child_name() == "wishes"
        self.wish_tools.set_visible(is_wishes)
        self.import_button.set_visible(is_wishes)
        self.catalogues.toolbar.set_visible(not is_wishes)

        if not is_wishes:
            self.catalogues.show()

    def on_focus(self, *_args):

        if self.sections.get_visible_child_name() == "wishes":
            self.view.grab_focus()
        else:
            self.catalogues.show()

        return True

    def highlight(self):
        if self.window.current_page_id != self.ID:
            self.window.notebook.request_tab_changed(self.page, is_important=True)

    # List #

    def _quality(self, username, file_paths):

        keys = [self.plugin.key(username, file_path) for file_path in file_paths]
        findings = [self.plugin.results[key] for key in keys if key in self.plugin.results]

        if len(keys) == 1:
            return seek_ui.describe(findings[0]) if findings else "not checked" if keys[0] in self.plugin.failed else ""

        levels = [finding["level"] for finding in findings]
        return "  ".join(f"{levels.count(level)} {mark}" for level, mark in seek_ui.MARKS.items() if level in levels)

    def _rows(self):
        """One entry for each wish: (rank, wish, columns, files)"""

        wishes = self.plugin.wishes
        rows = []

        for wish in dict.fromkeys([*wishes.claims, *wishes.names()]):
            status, rank = wishes.status(wish)
            claim = wishes.claims.get(wish)
            quality = user = ""
            files = []

            if claim is not None:
                username = claim["username"]
                user = self.plugin.user_text(username)
                audio = sorted(wishes.audio(wish))
                quality = self._quality(username, audio)

                if claim["kind"] == seek_rules.RELEASE and claim["ready"]:
                    files = [(path, path.rpartition("\\")[2], self._quality(username, [path])) for path in audio]

            rows.append((rank, wish, (quality, user, status), files))

        return sorted(rows, key=lambda row: (row[0], row[1].casefold()))

    def refresh(self):

        self.is_updating = True
        self.switch.set_active(bool(self.plugin.settings["auto_download"]))
        rows = self._rows()

        if rows != self.rows:
            if [(row[1], [file[0] for file in row[3]]) for row in rows] == \
                    [(row[1], [file[0] for file in row[3]]) for row in self.rows]:
                self._update(rows)
            else:
                self._rebuild(rows)

            self.rows = rows

        self.is_updating = False
        self.update_details()
        self.catalogues.refresh()
        found = self.plugin.new_version()

        if found is None:
            if self.update_button.get_visible():
                self.notice.set_visible(False)

        elif not self.update_button.get_visible() or not self.notice.get_visible():
            self.say_version(f"Seek {found['version']} is here. You have {self.plugin.version}.", can_update=True)

    def _update(self, rows):

        for index, (rank, _wish, columns, files) in enumerate(rows):
            iterator = self.store.get_iter((index,))

            for column, value in zip((self.QUALITY, self.USER, self.STATUS, self.WEIGHT),
                                     (*columns, 400 if rank else 700)):
                self.store.set_value(iterator, column, value)

            for file_index, file in enumerate(files):
                self.store.set_value(self.store.get_iter((index, file_index)), self.QUALITY, file[2])

    def _rebuild(self, rows):

        selected = self.selected()
        position = self._position()
        was_ready = any(row[1] == selected[0] and row[0] == 0 for row in self.rows)
        self.store.clear()

        for rank, wish, columns, files in rows:
            weight = 400 if rank else 700
            parent = self.store.append(None, [wish, "", wish, *columns, weight])

            for path, name, quality in files:
                self.store.append(parent, [wish, path, name, quality, "", "", 400])

        self.view.expand_all()

        path = self._find(selected)
        ready = [row for row in rows if row[0] == 0]

        if ready and was_ready and (path is None or path[0] >= len(ready)):
            # Decided. Go on to what took its place, so that a long list can be worked through.
            index = min(position[0], len(ready) - 1)
            path = (index,)

            if len(position) > 1 and ready[index][1] == selected[0]:
                path = (index, min(position[1], len(ready[index][3]) - 1))

        elif path is None and rows:
            path = (0,)

        if path is not None:
            self.view.get_selection().select_path(Gtk.TreePath.new_from_indices(list(path)))

    def _find(self, selected):

        for index, row in enumerate(self.store):
            if (row[self.WISH], row[self.FILE]) == selected:
                return (index,)

            for file_index, child in enumerate(row.iterchildren()):
                if (child[self.WISH], child[self.FILE]) == selected:
                    return (index, file_index)

        return None

    def _position(self):
        model, iterator = self.view.get_selection().get_selected()
        return None if iterator is None else model.get_path(iterator).get_indices()

    def selected(self):
        """Wish and virtual path. The path is empty for the wish itself."""

        model, iterator = self.view.get_selection().get_selected()
        return (None, None) if iterator is None else (model[iterator][self.WISH], model[iterator][self.FILE])

    # Lower half #

    def on_select(self, *_args):
        if not self.is_updating:
            self.problem = None
            self.update_details()

    def update_details(self):

        wish, file_path = self.selected()
        wishes = self.plugin.wishes
        claim = wishes.claims.get(wish)
        is_ready = claim is not None and claim["ready"]
        key = finding = None

        if is_ready:
            audio = sorted(wishes.audio(wish))

            if not file_path and len(audio) == 1:
                file_path = audio[0]

            if file_path:
                key = self.plugin.key(claim["username"], file_path)
                finding = self.plugin.results.get(key)

        content = (wish, file_path, is_ready, finding and finding["text"], self.plugin.failed.get(key), self.problem,
                   wishes.kind(wish) if wish else bool(self.rows), self.plugin.settings["auto_download"])

        if content == self.shown:
            return      # Drawing it again would close an open menu

        self.shown = content

        for child in (list(self.details) if seek_ui.GTK4 else self.details.get_children()):
            self.details.remove(child)

        if self.problem:
            self._add_text(self.problem)

        if wish is None:
            self._add_text(HELP if self.rows else NO_WISHES)

        elif not is_ready:
            self._add_kind(wish)

            if not self.plugin.settings["auto_download"]:
                self._add_text(HELP + " Turn it on at the top of this tab.")

        else:
            self._add_buttons(wish, file_path, claim)

            if finding is not None:
                self._add_text(finding["text"])
                picture = self.plugin.picture_path(key)

                if os.path.isfile(picture):
                    add(self.details, seek_ui.spectrogram(picture, finding["nyquist"], height=240))

            elif file_path:
                self._add_text(f"This file could not be checked: {self.plugin.failed.get(key, 'no result')}.")
            else:
                self._add_text("Select a track to see its spectrogram and decide about it alone.")

        if not seek_ui.GTK4:
            self.details.show_all()

    def _add_text(self, text):
        add(self.details, Gtk.Label(label=text, wrap=True, xalign=0, max_width_chars=100, visible=True))

    def _add_kind(self, wish):

        chooser = Gtk.ComboBoxText(visible=True)

        for kind in seek_rules.KINDS:
            chooser.append(kind, kind)

        chooser.set_active_id(self.plugin.wishes.kind(wish))
        chooser.connect("changed", self.plugin.safely(self.on_kind), wish)

        row = Gtk.Box(spacing=12, visible=True)
        label = Gtk.Label(label=f'For "{wish}", download:', ellipsize=Pango.EllipsizeMode.MIDDLE, visible=True)
        add(row, label, chooser)
        add(self.details, row)

    def _add_buttons(self, wish, file_path, claim):

        row = Gtk.Box(spacing=6, visible=True)
        is_all = not file_path

        for text, function, style in (
            ("_Keep All" if is_all else "_Keep", self.on_keep, "suggested-action"),
            ("_Reject All" if is_all else "_Reject", self.on_reject, "destructive-action"),
            (None if is_all else "_Play", self.on_play, None)
        ):
            if text is None:
                continue

            button = Gtk.Button(label=text, use_underline=True, visible=True)
            button.connect("clicked", self.plugin.safely(function), wish, file_path)

            if style:
                button.get_style_context().add_class(style)

            add(row, button)

        name = (file_path or claim["source"]).rpartition("\\")[2]
        add(row, Gtk.Label(label=name, ellipsize=Pango.EllipsizeMode.MIDDLE, xalign=0, hexpand=True, margin_start=6,
                           selectable=True, visible=True))
        add(self.details, row)

    # Choices #

    def on_import(self, *_args):

        if self.importer is None:
            # Imported here, because it needs the files that need this one
            import seek_import
            self.importer = seek_import.ImportWindow(self)

        self.importer.window.present()

    def on_switch(self, *_args):

        if not self.is_updating:
            self.plugin.settings["auto_download"] = self.switch.get_active()
            self.refresh()

    def on_kind(self, chooser, wish):
        self.plugin.wishes.set_kind(wish, chooser.get_active_id())
        self.refresh()

    def on_keep(self, _button, wish, file_path):
        self._decide(wish, True, file_path)

    def on_reject(self, _button, wish, file_path):
        self._decide(wish, False, file_path)

    def _decide(self, wish, keep, file_path):
        self.problem = self.plugin.wishes.decide(wish, keep, file_path or None)
        self.refresh()

    def on_play(self, _button, wish, file_path):

        path = self.plugin.wishes.claims[wish]["files"][file_path]["path"]

        if os.path.isfile(path):
            open_file_path(path)
        else:
            self.problem = f"{path} is not there any more."
            self.update_details()
