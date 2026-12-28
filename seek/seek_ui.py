# SPDX-FileCopyrightText: 2026 Seek contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Everything Seek adds to the Nicotine+ window.

Nicotine+ has no official way for plugins to do this, so this file relies on
its internals and nothing else in the plugin may. It only changes how rows are
drawn, never the data behind them.
"""

import os

from gi.repository import Gdk, GdkPixbuf, GLib, Gtk

from pynicotine.core import core
from pynicotine.events import events

import seek_links
import seek_rules
import seek_spectrum

GTK4 = Gtk.get_major_version() >= 4
MARKS = {seek_spectrum.GOOD: "✓", seek_spectrum.UNSURE: "·", seek_spectrum.SUSPECT: "⚠"}


def on_close(window, function):
    """GTK 4 has "destroy" too, but only sends it when nothing refers to the window any more."""
    window.connect("close-request" if GTK4 else "delete-event", function)


def add(box, *widgets):
    for widget in widgets:
        if GTK4:
            box.append(widget)
        else:
            box.add(widget)


def describe(finding):
    return f"{MARKS[finding['level']]} {finding['short']}"


def spectrogram(path, nyquist, height=seek_spectrum.HEIGHT):
    """The picture with its scale."""

    width = seek_spectrum.WIDTH
    overlay = Gtk.Overlay(halign=Gtk.Align.START, valign=Gtk.Align.START)
    pixbuf = GdkPixbuf.Pixbuf.new_from_file_at_scale(path, width, height, False)

    if GTK4:
        picture = Gtk.Picture.new_for_paintable(Gdk.Texture.new_for_pixbuf(pixbuf))
        picture.set_size_request(width, height)
        overlay.set_child(picture)
    else:
        overlay.add(Gtk.Image.new_from_pixbuf(pixbuf))

    step = 5000 if nyquist < 30000 else 10000

    for hz in range(step, int(nyquist), step):
        label = Gtk.Label(halign=Gtk.Align.START, valign=Gtk.Align.START, margin_start=6,
                          margin_top=max(0, round(height * (1 - hz / nyquist)) - 9))
        label.set_markup(f'<span foreground="white" background="black" size="small"> {hz // 1000} kHz </span>')
        overlay.add_overlay(label)

    return overlay


def attach(plugin):
    """Returns None when Nicotine+ runs without a window."""

    for callbacks in events._callbacks.values():
        for callback in callbacks:
            owner = getattr(callback, "__self__", None)

            if type(owner).__module__ == "pynicotine.gtkgui.application" and getattr(owner, "window", None):
                return Interface(plugin, owner.window)

    return None


class Interface:

    def __init__(self, plugin, window):

        self.plugin = plugin
        self.window = window
        self.dialogs = {}       # key: SpectrumWindow
        self.lists = []         # (tree view, column, renderer) drawn by Seek
        self.menu_section = None
        self.tidy_windows = set()
        self.search_pages = {}  # id of a search tab: SearchPage

        downloads = window.downloads
        self._draw(downloads.tree_view, "user", self._draw_user)
        self._draw(downloads.tree_view, "status", self._draw_status)

        menu = downloads.popup_menu
        menu.add_items(("", None), *((f"#{name}", plugin.safely(function)) for name, function in self.menu_items()))
        menu.update_model()
        self.menu_section = menu.menu_section

        # Search tabs come and go, so every new one has to be caught
        search = window.search
        create_page = search.create_page

        def create_page_and_draw(*args, **kwargs):
            page = create_page(*args, **kwargs)
            plugin.safely(self._draw_search)(page)
            return page

        search.create_page = create_page_and_draw

        for page in search.pages.values():
            self._draw_search(page)

        self.link = None        # The link being looked up
        self.entry_handler = window.search_entry.connect("changed", plugin.safely(self.on_search_text))

        # Imported here, because it needs this file
        import seek_review
        self.review = seek_review.ReviewTab(plugin, window)
        self.refresh()

    def detach(self):

        for dialog in (*self.dialogs.values(), *self.tidy_windows):
            dialog.window.close()

        self.window.search_entry.disconnect(self.entry_handler)
        self.review.detach()
        self.window.search.__dict__.pop("create_page", None)
        self._forget_closed_tabs()

        for extras in self.search_pages.values():
            extras.detach()

        self.search_pages.clear()

        for _tree_view, column, renderer in self.lists:
            column.set_cell_data_func(renderer, None)

        self.refresh()
        self.lists.clear()

        menu = self.window.downloads.popup_menu

        for index in range(menu.model.get_n_items()):
            if menu.model.get_item_link(index, "section") == self.menu_section:
                menu.model.remove(index)
                break

        for name, _function in self.menu_items():
            action = menu.actions.pop(name, None)
            menu.items.pop(name, None)

            if action is not None:
                menu.application.remove_action(action.get_name())

    def refresh(self, key=None):

        for tree_view, _column, _renderer in self.lists:
            if tree_view.widget is not None:
                tree_view.widget.queue_draw()

        if key in self.dialogs:
            self.dialogs[key].update()

        self.refresh_wishes()

    def refresh_wishes(self):
        self.review.refresh()

    def redraw_downloads(self):
        """For the minutes that a stuck download has been stuck."""

        if self.window.current_page_id == self.window.downloads_page.id:
            self.window.downloads.tree_view.widget.queue_draw()

    def save_views(self):

        self.plugin._save("views.json", self.plugin.views)
        self._forget_closed_tabs()

        for extras in self.search_pages.values():
            extras.fill_views()

    def highlight(self):
        self.review.highlight()

    # Links #

    def _link_in_search(self):

        text = self.window.search_entry.get_text().strip()
        return text if self.plugin.settings["resolve_links"] and seek_links.provider(text) else None

    def on_search_text(self, *_args):

        link = self._link_in_search()

        if link:
            # Somebody may be typing it, so wait until it stays the same for a moment
            GLib.timeout_add(300, self.plugin.safely(self._look_up), link)

    def _look_up(self, link):

        if link == self._link_in_search() and link != self.link:
            self.link = link
            self.plugin.log("Looking up the link…")
            self.plugin.look_up_link(link, self._show_search)

    def _show_search(self, link, query):
        """Put the words where the link was, to be read, changed and sent."""

        self.link = None

        if query and self.plugin.ui is self and link == self._link_in_search():
            self.window.search_entry.set_text(query)
            self.window.search_entry.set_position(-1)
            self.plugin.log("This is what the link will search for. Change it if you like, then press Enter.")

    # Lists #

    def _forget_closed_tabs(self):

        pages = self.window.search.pages.values()
        open_views = {id(page.tree_view) for page in pages}
        open_views.add(id(self.window.downloads.tree_view))
        self.lists = [entry for entry in self.lists if id(entry[0]) in open_views]
        self.search_pages = {id(page): self.search_pages[id(page)] for page in pages if id(page) in self.search_pages
                             and self.search_pages[id(page)].page is page}

    def _draw_search(self, page):

        self._forget_closed_tabs()

        if id(page) not in self.search_pages:
            self._draw(page.tree_view, "user", self._draw_user)
            self._draw(page.tree_view, "quality", self._draw_quality)

            # Imported here, because it needs this file
            import seek_search
            self.search_pages[id(page)] = seek_search.SearchPage(self, page)

    def _draw(self, tree_view, column_id, function):

        for column in tree_view.widget.get_columns():
            if column.id != column_id:
                continue

            renderer = column.get_cells()[0]
            indexes = tree_view._column_ids
            column.set_cell_data_func(renderer, self.plugin.safely(function), indexes)
            self.lists.append((tree_view, column, renderer))

    def _draw_user(self, _column, renderer, model, iterator, indexes):

        username = model.get_value(iterator, indexes["user"])

        if username:
            renderer.set_property("text", self.plugin.user_text(username))

    def _draw_quality(self, _column, renderer, model, iterator, indexes):

        file = model.get_value(iterator, indexes["file_data"])

        if file is None or not self.plugin.settings["flag_fakes"]:
            return

        kbps = seek_rules.real_kbps(file.path, model.get_value(iterator, indexes["size_data"]), file.attributes)

        if kbps is not None:
            claim = file.attributes.get(seek_rules.BITRATE)
            renderer.set_property("text", f"⚠ ~{kbps}, says {claim}" if claim else f"⚠ ~{kbps}, too small")

    def _draw_status(self, _column, renderer, model, iterator, indexes):

        transfer = model.get_value(iterator, indexes["transfer_data"])

        if transfer is None:
            return

        if transfer.status != "Finished":
            text = transfer.virtual_path and self.plugin.downloads.stuck_for(transfer)

            if text:
                renderer.set_property("text", text)

            return

        key = self.plugin.key(transfer.username, transfer.virtual_path)
        finding = self.plugin.results.get(key)

        if key in self.plugin.pending:
            text = "checking…"
        elif finding is not None:
            text = describe(finding)
        else:
            return

        renderer.set_property("text", f"{model.get_value(iterator, indexes['status'])}  {text}")

    # Menu #

    def menu_items(self):
        return ("Check _Quality…", self.on_check), ("Fix _Tags and Cover…", self.on_tidy)

    def on_tidy(self, *_args):

        files = {}

        for transfer in self.window.downloads.selected_transfers:
            if transfer.status == "Finished" and seek_spectrum.is_audio(transfer.virtual_path):
                path, exists = core.downloads.get_complete_download_file_path(
                    transfer.username, transfer.virtual_path, transfer.size, transfer.folder_path)

                if exists:
                    files[path] = transfer

        if not files:
            self.plugin.log("Select finished music that is still in your download folder")
            return

        # Imported here, because it needs this file
        import seek_tidy
        self.tidy_windows.add(seek_tidy.TidyWindow(self, files))

    def on_check(self, *_args):

        # A window for each of 200 selected files helps nobody
        transfers = [transfer for transfer in self.window.downloads.selected_transfers
                     if seek_spectrum.is_audio(transfer.virtual_path)][:200]

        for transfer in transfers:
            key = self.plugin.key(transfer.username, transfer.virtual_path)
            has_picture = key in self.plugin.results and os.path.isfile(self.plugin.picture_path(key))

            if not has_picture and key not in self.plugin.pending:
                path, exists = core.downloads.get_complete_download_file_path(
                    transfer.username, transfer.virtual_path, transfer.size, transfer.folder_path)

                if exists:
                    self.plugin.check(transfer.username, transfer.virtual_path, path)
                else:
                    self.plugin.failed[key] = ("the file is not in your download folder. "
                                               "It may be unfinished, moved or renamed")

        self.refresh()

        if transfers:
            self.show(transfers[0].username, transfers[0].virtual_path)

    def show(self, username, virtual_path):

        key = self.plugin.key(username, virtual_path)

        if key not in self.dialogs:
            self.dialogs[key] = SpectrumWindow(self, key, virtual_path.rpartition("\\")[2])

        self.dialogs[key].window.present()


class SpectrumWindow:

    def __init__(self, interface, key, name):

        self.interface = interface
        self.key = key
        self.window = Gtk.Window(title=name, transient_for=interface.window.widget, destroy_with_parent=True,
                                 resizable=False)
        on_close(self.window, interface.plugin.safely(self.on_close))

        self.box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_top=18, margin_bottom=18,
                           margin_start=18, margin_end=18)

        if GTK4:
            self.window.set_child(self.box)
        else:
            self.window.add(self.box)

        self.update()

    def on_close(self, *_args):
        self.interface.dialogs.pop(self.key, None)

    def update(self):

        children = list(self.box) if GTK4 else self.box.get_children()

        for child in children:
            self.box.remove(child)

        plugin = self.interface.plugin
        finding = plugin.results.get(self.key)
        picture = plugin.picture_path(self.key)

        if self.key in plugin.pending:
            self._add_text("Checking… this takes a few seconds.")

        elif self.key in plugin.failed:
            self._add_text(f"This file could not be checked: {plugin.failed[self.key]}.")

        elif finding is not None:
            self._add_text(finding["text"])

            if os.path.isfile(picture):
                self._add(spectrogram(picture, finding["nyquist"]))
                self._add_text("Time runs from left to right, pitch from bottom to top. A flat edge with nothing "
                               "above it is how a converted file looks. This is a hint, not proof: your ears decide.",
                               small=True)

        if not GTK4:
            self.box.show_all()

    def _add(self, widget):

        if GTK4:
            self.box.append(widget)
        else:
            self.box.add(widget)

    def _add_text(self, text, small=False):

        label = Gtk.Label(label=text, wrap=True, xalign=0, selectable=not small, max_width_chars=80)

        if small:
            label.get_style_context().add_class("dim-label")

        self._add(label)
