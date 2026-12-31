# SPDX-FileCopyrightText: 2026 Seek contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""The compact Downloads tab: users, folders and files share one column, and only what is unfinished has a bar.

Like seek_ui, this relies on the internals of Nicotine+, and only changes how rows are drawn.
"""

import os

from gi.repository import GLib, Gtk, Pango

from pynicotine.config import config

import seek_spectrum

SAVED = "columns.json"
WIDTHS = {"filename": 300, "user": 150, "status": 160, "percent": 92, "size": 140, "speed": 95, "time_left": 100}
PADDING = 3                 # Above and below the text and the bars. Nicotine+ has 4
QUIET = {"Finished", "Filtered", "Queued", "Getting status", "Paused"}


def faint(text):
    """Less important, in the colours of any theme"""
    return f'<span alpha="60%">{GLib.markup_escape_text(text)}</span>'


def short_size(text, is_started=True):
    """'15.4 MiB / 36.7 MiB' as '15.4 / 36.7 MiB', and only the size of what has not started"""

    done, separator, size = text.partition(" / ")

    if not separator:
        return text

    if not is_started:
        return size

    number, _space, unit = done.rpartition(" ")
    return f"{number} / {size}" if number and unit == size.rpartition(" ")[2] else text


class CompactDownloads:

    def __init__(self, interface):

        self.plugin = interface.plugin
        self.draw_status = interface._draw_status
        self.page = interface.window.downloads
        self.tree_view = self.page.tree_view
        self.view = self.tree_view.widget
        self.columns = {column.id: column for column in self.view.get_columns()}
        self.cells = {name: column.get_cells()[0] for name, column in self.columns.items()}
        self.is_on = False
        self.before = {}        # The columns as Nicotine+ has them, to put them back
        self.follow_setting()

    def follow_setting(self):

        if self.plugin.settings["compact_downloads"] != self.is_on:
            if self.is_on:
                self.detach()
            else:
                self._attach()

        if self.is_on:
            self._fit_rows()

    def _attach(self):

        saved = config.sections["columns"].get("download") or {}
        self.before = {name: {**state, **saved.get(name, {})} for name, state in self._layout().items()}
        self.title = self.columns["filename"].get_title()
        self.padding = {name: cell.get_padding() for name, cell in self.cells.items()}
        self.ellipsize = self.cells["filename"].get_property("ellipsize")
        self.height = None
        self.is_ungrouped = False
        self.is_on = True

        # From here on, Nicotine+ would remember these columns as its own
        self.tree_view.save_columns = self._save_sorting

        layout = self.plugin._load(SAVED) or {
            name: {"visible": name != "user", "width": width} for name, width in WIDTHS.items()}
        self._arrange({**layout, **{name: {"visible": False, "width": 0} for name in self.columns if name not in layout}})

        self.columns["filename"].set_title("Name")

        for name, function in (("filename", self._draw_name), ("status", self._figure(self.draw_status)),
                               ("percent", self._figure(self._draw_percent)), ("size", self._figure(self._draw_size)),
                               ("speed", self._figure()), ("time_left", self._figure())):
            self._draw(name, function)

        for name, cell in self.cells.items():
            cell.set_padding(self.padding[name][0], PADDING if name == "percent" else 0)

        self.handler = self.view.connect("notify::model", self.plugin.safely(self._on_grouping))
        self._on_grouping()

    def detach(self):

        if not self.is_on:
            return

        self.plugin._save(SAVED, self._layout())
        self.is_on = False
        self.view.disconnect(self.handler)

        for name in ("filename", "percent", "size", "speed", "time_left"):
            self.columns[name].set_cell_data_func(self.cells[name], None)

        self._draw("status", self.draw_status)

        for name, cell in self.cells.items():
            cell.set_padding(*self.padding[name])
            cell.set_fixed_size(-1, -1)
            cell.set_property("visible", True)

        self.cells["filename"].set_property("ellipsize", self.ellipsize)
        self.columns["filename"].set_title(self.title)
        self._arrange(self.before)
        self._measure_rows()

        # Only now, or Nicotine+ would remember columns that are not back yet
        self._save_sorting()
        self.tree_view.__dict__.pop("save_columns", None)

    # Columns #

    def _layout(self):
        return {column.id: {"visible": column.get_visible(), "width": column.get_fixed_width()}
                for column in self.view.get_columns()}

    def _arrange(self, layout):

        previous = None

        for name, state in layout.items():
            column = self.columns.get(name)

            if column is None:
                continue

            self.view.move_column_after(column, previous)
            column.set_visible(state.get("visible", True))
            column.set_resizable(column.type != "icon")
            previous = column

            if state.get("width", 0) > 0:
                column.set_fixed_width(state["width"])

        self.tree_view._update_column_properties()

    def _fit_rows(self):
        """One height for all cells, or rows with a bar would be higher than the rest. It follows the font."""

        height = self.view.create_pango_layout("").get_pixel_size()[1] + 2 * PADDING

        if height != self.height:
            self.height = height

            for cell in self.cells.values():
                cell.set_fixed_size(-1, height)

            self._measure_rows()

    def _measure_rows(self):
        """GTK remembers how high every row was, until it gets the rows anew."""

        model = self.view.get_model()
        expanded = []
        self.view.map_expanded_rows(lambda _view, path, *_args: expanded.append(path.to_string()))
        self.view.set_model(None)
        self.view.set_model(model)

        for path in expanded:
            self.view.expand_row(Gtk.TreePath.new_from_string(path), False)

    def _save_sorting(self):
        """Nicotine+ keeps its own columns, for when Seek is gone, with the sorting of today."""

        tree_view = self.tree_view

        for name, state in self.before.items():
            state.pop("sort", None)

            if self.columns[name].get_sort_column_id() == tree_view._sort_column != tree_view._default_sort_column:
                state["sort"] = "descending" if tree_view._sort_type == Gtk.SortType.DESCENDING else "ascending"

        config.sections["columns"]["download"] = self.before

    def _on_grouping(self, *_args):
        """Without groups there are no rows for the users, so they need their column."""

        is_ungrouped = self.page.grouping_mode == "ungrouped"

        if is_ungrouped != self.is_ungrouped:
            self.is_ungrouped = is_ungrouped
            self.columns["user"].set_visible(is_ungrouped)
            self.tree_view._update_column_properties()

    # Rows #

    def _draw(self, name, function):
        self.columns[name].set_cell_data_func(
            self.cells[name], self.plugin.safely(function), self.tree_view._column_ids)

    def _figure(self, draw=None):
        """Leaves out what a user adds up to while the folders below say the same."""

        def show(column, renderer, model, iterator, indexes):

            transfer = model.get_value(iterator, indexes["transfer_data"])
            is_heading = (self.page.grouping_mode == "folder_grouping" and transfer is not None
                          and transfer.virtual_path is None and transfer.folder_path is None
                          and self.view.row_expanded(model.get_path(iterator)))
            renderer.set_property("visible", not is_heading)

            if draw is not None and not is_heading:
                draw(column, renderer, model, iterator, indexes)

        return show

    def _draw_name(self, _column, renderer, model, iterator, indexes):

        transfer = model.get_value(iterator, indexes["transfer_data"])

        if transfer is None:
            return

        username, folder = transfer.username, os.path.basename((transfer.folder_path or "").rstrip(os.sep))
        shorten = Pango.EllipsizeMode.MIDDLE        # What comes last is a number of files, or the kind of file

        if transfer.virtual_path:
            markup = GLib.markup_escape_text(transfer.virtual_path.rpartition("\\")[2])

            if self.page.grouping_mode != "folder_grouping":
                markup += "   " + faint(folder)
                shorten = Pango.EllipsizeMode.END

        elif transfer.folder_path is not None:
            _row, files = self.page.paths.get(username + transfer.folder_path, (None, ()))
            finished = sum(file.status == "Finished" for file in files)
            count = f"{finished} of {len(files)}" if finished < len(files) else str(finished)
            count += " file" if len(files) == 1 else " files"
            markup = f"<b>{GLib.markup_escape_text(folder or transfer.folder_path)}</b>   {faint(count)}"

        else:
            markup = GLib.markup_escape_text(username) + faint(self.plugin.user_text(username)[len(username):])

        renderer.set_property("ellipsize", shorten)
        renderer.set_property("markup", markup)

    @staticmethod
    def write_status(renderer, transfer, status, note, finding):
        """The status Nicotine+ shows, and what Seek has to say about it. What is fine keeps quiet."""

        is_quiet = transfer.status in QUIET

        if note:
            # That it has finished goes without saying when its sound has been looked at
            status = note
            is_quiet = finding["level"] != seek_spectrum.SUSPECT if finding else transfer.status == "Finished"

        elif transfer.status == "Queued" and transfer.queue_position:
            status = f"{status} #{transfer.queue_position}"

        renderer.set_property("markup", faint(status) if is_quiet else GLib.markup_escape_text(status))

    def _draw_percent(self, _column, renderer, model, iterator, indexes):

        transfer = model.get_value(iterator, indexes["transfer_data"])
        percent = model.get_value(iterator, indexes["percent"])
        renderer.set_property("visible", 0 < percent < 100 or (transfer is not None and transfer.status == "Transferring"))

    def _draw_size(self, _column, renderer, model, iterator, indexes):
        renderer.set_property("text", short_size(model.get_value(iterator, indexes["size"]) or "",
                                                 model.get_value(iterator, indexes["current_bytes_data"]) > 0))
