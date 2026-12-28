# SPDX-FileCopyrightText: 2026 Seek contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""What Seek adds to a search tab: the best picks above the results, and saved views."""

from gi.repository import GLib, Gtk, Pango

from pynicotine.core import core
from pynicotine.utils import human_size

import seek_rules

from seek_ui import GTK4, add

LOSSLESS_TYPES = "flac wav aiff aif ape wv"
BUILT_IN = {
    "Everything": {"filters": {}},
    "Lossless": {"filters": {"filtertype": LOSSLESS_TYPES}},
    "Lossless, can send now": {"filters": {"filtertype": LOSSLESS_TYPES, "filterslot": True}},
    "320 kbps and better": {"filters": {"filterbr": ">=320"}}
}


class SearchPage:

    DELAY = 800         # Milliseconds. Results arrive in bursts of hundreds.

    def __init__(self, interface, page):

        self.interface = interface
        self.plugin = interface.plugin
        self.page = page
        self.timer = None
        self.shown = None
        self.buttons = []

        # Between the filters and the results
        self.strip = Gtk.Box(spacing=6, homogeneous=True, margin_start=6, margin_end=6, margin_bottom=6, visible=False)
        self._insert_after(self.strip, page.filters_container)

        self.popover = Gtk.Popover()
        self.menu = Gtk.MenuButton(popover=self.popover, tooltip_text="Your favorite filters and columns", visible=True)

        if GTK4:
            self.menu.set_label("Views")
        else:
            self.menu.add(Gtk.Label(label="Views", visible=True))

        self.menu.get_style_context().add_class("flat")
        self._insert_after(self.menu, page.filters_button)
        self.fill_views()

        # Nicotine+ calls this whenever results arrive or the filters change
        count = page.update_result_counter

        def update_result_counter(*args, **kwargs):
            count(*args, **kwargs)
            self.schedule()

        page.update_result_counter = update_result_counter
        self.schedule()

    @staticmethod
    def _insert_after(widget, sibling):

        parent = sibling.get_parent()

        if GTK4:
            parent.insert_child_after(widget, sibling)
        else:
            position = parent.get_children().index(sibling) + 1
            parent.add(widget)
            parent.reorder_child(widget, position)

    def detach(self):

        if self.timer is not None:
            GLib.source_remove(self.timer)
            self.timer = None

        self.page.__dict__.pop("update_result_counter", None)

        for widget in (self.strip, self.menu):
            widget.get_parent().remove(widget)

    # Best picks #

    def schedule(self):
        if self.timer is None:
            self.timer = GLib.timeout_add(self.DELAY, self.plugin.safely(self.update))

    def update(self):

        self.timer = None

        if self.page not in self.interface.window.search.pages.values():
            return      # Closed in the meantime

        if any(button.get_state_flags() & Gtk.StateFlags.PRELIGHT for button in self.buttons):
            # Never swap a file under somebody's mouse
            self.schedule()
            return

        picks = self.picks() if self.plugin.settings["show_picks"] and self.page.show_page else {}
        shown = [(name, copy["username"], copy["source"], self._is_added(copy)) for name, copy in picks.items()]

        if shown == self.shown:
            return

        self.shown = shown
        self.buttons.clear()

        for child in (list(self.strip) if GTK4 else self.strip.get_children()):
            self.strip.remove(child)

        for name, copy in picks.items():
            self._add_card(name, copy)

        self.strip.set_visible(bool(picks))

    def picks(self):

        page = self.page
        search = core.search.searches.get(page.token)

        if search is None:
            return {}

        column = page.tree_view._column_ids
        files = []

        for row in page.all_data:
            path = row[column["file_data"]].path
            # Files for buddies only. Nicotine+ 3.3 says so in the name, later versions in a column.
            is_private = (not row[column["public_data"]] if "public_data" in column
                          else row[column["filename"]] != path.rpartition("\\")[2])

            if not is_private and page.check_filter(row):
                files.append({
                    "username": row[column["user"]], "path": path, "size": row[column["size_data"]],
                    "attributes": row[column["file_data"]].attributes, "queue": row[column["in_queue_data"]],
                    "free": not row[column["in_queue_data"]], "speed": row[column["speed_data"]]
                })

        return seek_rules.best_picks(
            files, seek_rules.words(" ".join(search.included_words)), self.plugin.trust,
            lossless_only=self.plugin.settings["lossless_only"], lowest_kbps=self.plugin.settings["lowest_bitrate"])

    @staticmethod
    def _is_added(copy):
        return all(copy["username"] + path in core.downloads.transfers for path, _size, _attributes in copy["files"])

    def _add_card(self, name, copy):

        source = copy["source"].rstrip("\\").rpartition("\\")[2]
        size = human_size(sum(size for _path, size, _attributes in copy["files"]))
        kind = seek_rules.extension(copy["files"][0][0]).lstrip(".").upper()
        kbps = (copy["files"][0][2] or {}).get(seek_rules.BITRATE)
        details = [f"{kind} {kbps}" if kbps and not copy["lossless"] else kind, size,
                   self.plugin.user_text(copy["username"]),
                   "can send now" if copy["free"] else f"{copy['queue']} waiting"]

        if copy["kind"] == seek_rules.RELEASE:
            details.insert(0, f"{len(copy['files'])} tracks")

        title = Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END, visible=True)
        title.set_markup(f"<b>{name}</b>  {GLib.markup_escape_text(source)}")
        title.set_tooltip_text(copy["source"])
        line = Gtk.Label(label="  ·  ".join(details), xalign=0, ellipsize=Pango.EllipsizeMode.END, visible=True)
        line.set_tooltip_text(line.get_text())
        line.get_style_context().add_class("dim-label")
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3, hexpand=True, visible=True)
        add(text, title, line)

        is_added = self._is_added(copy)
        button = Gtk.Button(label="Added" if is_added else "Download", sensitive=not is_added,
                            valign=Gtk.Align.CENTER, visible=True)
        button.connect("clicked", self.plugin.safely(self.on_download), copy)
        self.buttons.append(button)

        row = Gtk.Box(spacing=12, margin_top=6, margin_bottom=6, margin_start=12, margin_end=6, visible=True)
        add(row, text, button)
        frame = Gtk.Frame(visible=True)

        if GTK4:
            frame.set_child(row)
        else:
            frame.add(row)

        add(self.strip, frame)

    def on_download(self, button, copy):

        button.set_sensitive(False)
        button.set_label("Added")

        if copy["kind"] == seek_rules.RELEASE:
            self.plugin.downloads.get_folder(copy["username"], copy["source"], copy["files"])
            return

        path, size, attributes = copy["files"][0]
        core.downloads.enqueue_download(copy["username"], path, size=size, file_attributes=attributes)

    # Views #

    def fill_views(self):

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3, margin_top=6, margin_bottom=6,
                      margin_start=6, margin_end=6, visible=True)

        for name, view in (*BUILT_IN.items(), *self.plugin.views.items()):
            button = Gtk.Button(hexpand=True, visible=True)
            label = Gtk.Label(label=name, xalign=0, visible=True)

            if GTK4:
                button.set_child(label)
            else:
                button.add(label)

            button.get_style_context().add_class("flat")
            button.connect("clicked", self.plugin.safely(self.on_view), view)
            row = Gtk.Box(spacing=6, visible=True)
            add(row, button)

            if name in self.plugin.views:
                remove = Gtk.Button(label="✕", tooltip_text=f"Delete {name}", visible=True)
                remove.get_style_context().add_class("flat")
                remove.connect("clicked", self.plugin.safely(self.on_remove_view), name)
                add(row, remove)

            add(box, row)

        entry = Gtk.Entry(placeholder_text="Name for the current view", width_chars=26, visible=True)
        save = Gtk.Button(label="Save", visible=True)

        for widget, signal in ((entry, "activate"), (save, "clicked")):
            widget.connect(signal, self.plugin.safely(self.on_save_view), entry)

        row = Gtk.Box(spacing=6, visible=True)
        add(row, entry, save)
        add(box, Gtk.Separator(margin_top=3, margin_bottom=3, visible=True), row)

        if GTK4:
            self.popover.set_child(box)
        else:
            if self.popover.get_child() is not None:
                self.popover.remove(self.popover.get_child())

            self.popover.add(box)

    def on_view(self, _button, view):

        page = self.page
        self.popover.popdown()

        mode = view.get("grouping")

        if mode and mode != page.grouping_mode:
            # The name of the action is random, but the menu knows it
            name = page.grouping_button.get_menu_model().get_item_attribute_value(0, "action", None).get_string()
            page.window.lookup_action(name.partition(".")[2]).change_state(GLib.Variant("s", mode))

        if "hidden_columns" in view:
            for column in page.tree_view.widget.get_columns():
                column.set_visible(column.id not in view["hidden_columns"])

            page.tree_view._update_column_properties()

        page.set_filters({name: (None, value) for name, value in view["filters"].items()})

    def on_save_view(self, _widget, entry):

        name = " ".join(entry.get_text().split())

        if not name or name in BUILT_IN:
            return

        page = self.page
        self.plugin.views[name] = {
            "filters": {name: text for name, (_value, text) in page.filters.items() if text},
            "grouping": page.grouping_mode,
            "hidden_columns": [column.id for column in page.tree_view.widget.get_columns() if not column.get_visible()]
        }
        self.popover.popdown()
        self.interface.save_views()

    def on_remove_view(self, _button, name):
        self.plugin.views.pop(name, None)
        self.interface.save_views()
