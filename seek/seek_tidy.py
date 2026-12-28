# SPDX-FileCopyrightText: 2026 Seek contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""The window that suggests better tags and a cover for finished downloads. Nothing changes until Apply."""

import os

from gi.repository import Gdk, GdkPixbuf, GLib, Gtk, Pango

import seek_links
import seek_rules
import seek_tags
import seek_ui

from seek_ui import add

HELP = "Check the artist and album, then look them up on MusicBrainz. Nothing changes until you choose Apply."


class TidyWindow:

    CHOSEN, FILE, FIELD_NAME, NOW, BETTER, PATH, FIELD = range(7)

    def __init__(self, interface, transfers):

        self.interface = interface
        self.plugin = plugin = interface.plugin
        self.transfers = transfers      # path: transfer
        self.files = {}                 # path: tags
        self.release = None
        self.cover = None
        self.undo = None                # What Apply changed: (tags, files with a new cover, saved covers)
        self.request = 0                # Answers to earlier questions are ignored
        self.is_updating = False

        self.window = Gtk.Window(title="Tags and Cover", transient_for=interface.window.widget,
                                 destroy_with_parent=True)
        self.window.set_default_size(900, 600)
        seek_ui.on_close(self.window, plugin.safely(self.on_close))

        self.artist = Gtk.Entry(placeholder_text="Artist", hexpand=True, visible=True)
        self.album = Gtk.Entry(placeholder_text="Album", hexpand=True, visible=True)
        self.look_up = self._button("_Look Up", self.on_look_up)

        for entry in (self.artist, self.album):
            entry.connect("activate", plugin.safely(self.on_look_up))

        top = Gtk.Box(spacing=6, visible=True)
        add(top, self.artist, self.album, self.look_up)

        self.chooser = Gtk.ComboBoxText(hexpand=True, visible=False)
        self.chooser.connect("changed", plugin.safely(self.on_release))

        for renderer in self.chooser.get_cells():
            renderer.set_property("ellipsize", Pango.EllipsizeMode.END)

        self.message = Gtk.Label(label=HELP, wrap=True, xalign=0, visible=True)

        self.store = Gtk.ListStore(bool, *[str] * 6)
        view = Gtk.TreeView(model=self.store, visible=True)
        toggle = Gtk.CellRendererToggle()
        toggle.connect("toggled", plugin.safely(self.on_toggle))
        view.append_column(Gtk.TreeViewColumn("", toggle, active=self.CHOSEN))

        for title, column_id, width in (("File", self.FILE, 200), ("Tag", self.FIELD_NAME, 90), ("Now", self.NOW, 180),
                                        ("Better (click to change)", self.BETTER, 200)):
            renderer = Gtk.CellRendererText(ellipsize=Pango.EllipsizeMode.END, ypad=4)
            column = Gtk.TreeViewColumn(title, renderer, text=column_id)
            column.set_resizable(True)
            column.set_fixed_width(width)
            column.set_expand(column_id != self.FIELD_NAME)
            view.append_column(column)

            if column_id == self.BETTER:
                renderer.set_property("editable", True)
                renderer.connect("edited", plugin.safely(self.on_edited))

        self.picture = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, valign=Gtk.Align.START, visible=True)
        self.picture.set_size_request(200, 200)
        middle = Gtk.Box(spacing=12, visible=True)
        add(middle, interface.review._scrolled(view, vexpand=True), self.picture)

        self.in_files = Gtk.CheckButton(label="Put the cover in files without one", active=True, visible=True)
        self.in_folder = Gtk.CheckButton(label="Save it as cover.jpg too", visible=True)
        self.sort = Gtk.CheckButton(label="Sort into Artist/Year - Album", active=bool(plugin.settings["organise"]),
                                    visible=True)
        self.undo_button = self._button("_Undo", self.on_undo)
        self.apply_button = self._button("_Apply", self.on_apply)
        self.apply_button.get_style_context().add_class("suggested-action")
        self.sort.connect("toggled", plugin.safely(self.update))
        bottom = Gtk.Box(spacing=12, visible=True)
        add(bottom, self.in_files, self.in_folder, self.sort, Gtk.Box(hexpand=True, visible=True), self.undo_button,
            self.apply_button)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_top=18, margin_bottom=18,
                      margin_start=18, margin_end=18, visible=True)
        add(box, top, self.chooser, self.message, middle, bottom)

        if seek_ui.GTK4:
            self.window.set_child(box)
        else:
            self.window.add(box)

        self.update()
        self.window.present()
        self.read_files(self.on_files)

    def _button(self, text, function):
        button = Gtk.Button(label=text, use_underline=True, visible=True)
        button.connect("clicked", self.plugin.safely(function))
        return button

    def on_close(self, *_args):
        self.request += 1
        self.interface.tidy_windows.discard(self)

    def _ask(self, function, done):
        """Run something slow, and only listen to the answer if nothing else was asked since."""

        self.request += 1
        request = self.request

        def answer(result, error):
            if request == self.request:
                done(result, error)

        self.plugin.in_background(function, answer)

    # Looking up #

    def read_files(self, done):

        paths = list(self.transfers)

        def read():
            files, problems = {}, []

            for path in paths:
                try:
                    files[path] = seek_tags.read(path)
                except seek_tags.TagError as error:
                    problems.append(str(error))

            return files, problems

        self._ask(read, done)

    def on_files(self, result, error):

        if error is not None:
            raise error

        self.files, problems = result

        if not self.files:
            self.message.set_text(". ".join(problems) or "There is nothing to tag here.")
            return

        tags = next((tags for tags in self.files.values() if tags["album"]), next(iter(self.files.values())))
        artist, album = tags["albumartist"] or tags["artist"], tags["album"]

        if not album:
            # Folders are usually called "Artist - Album (Year)"
            folder = next(iter(self.transfers.values())).virtual_path.split("\\")[-2:-1]
            name = seek_rules.EXTRAS.sub(" ", folder[0].replace("_", " ")) if folder else ""
            before, _separator, album = name.rpartition(" - ")
            artist = artist or seek_links._tidy(before)

        self.artist.set_text(seek_links._tidy(artist))
        self.album.set_text(seek_links._tidy(album))
        self.update()

        if album:
            self.on_look_up()

    def on_look_up(self, *_args):

        artist, album, count = self.artist.get_text().strip(), self.album.get_text().strip(), len(self.files)

        if self.files:
            self.clear()
            self.message.set_text("Asking MusicBrainz…")
            self._ask(lambda: seek_tags.find_releases(artist, album, count), self.on_releases)

    def clear(self):

        self.release = self.cover = None
        self.store.clear()
        self.is_updating = True
        self.chooser.remove_all()
        self.chooser.set_visible(False)
        self.is_updating = False
        self.show_cover()
        self.update()

    def on_releases(self, releases, error):

        if error is not None:
            self.message.set_text(f"That did not work: {error}.")
            return

        if not releases:
            self.message.set_text("MusicBrainz does not know this one. Try another spelling, or only the album. "
                                  "Small and new releases are often missing.")
            return

        self.is_updating = True

        for release in releases:
            self.chooser.append(release["id"], release["name"])

        self.is_updating = False
        self.chooser.set_visible(True)
        self.chooser.set_active(0)

    def on_release(self, *_args):

        release_id = self.chooser.get_active_id()

        if self.is_updating or not release_id:
            return

        self.message.set_text("Reading the release…")

        def read():
            release = seek_tags.read_release(release_id)
            return release, seek_tags.find_cover(release_id, release["artist"], release["title"])

        self._ask(read, self.on_details)

    def on_details(self, result, error):

        if error is not None:
            self.message.set_text(f"That did not work: {error}.")
            return

        self.release, self.cover = result
        self.show_changes()
        self.show_cover()

        matched = len(seek_tags.match_tracks(self.files, self.release["tracks"]))
        text = f"{matched} of {len(self.files)} files are on this release."

        if matched and not len(self.store):
            text += " Their tags are fine already."

        self.message.set_text(text + (" There is no cover for it." if self.cover is None else ""))
        self.update()

    def show_changes(self):

        self.store.clear()

        for path, field, now, better in seek_tags.propose(self.files, self.release):
            self.store.append([True, os.path.basename(path), seek_tags.FIELDS[field], now, better, path, field])

    def show_cover(self):

        for child in (list(self.picture) if seek_ui.GTK4 else self.picture.get_children()):
            self.picture.remove(child)

        if self.cover is None:
            return

        loader = GdkPixbuf.PixbufLoader()

        try:
            loader.write(self.cover[0])
            loader.close()
            pixbuf = loader.get_pixbuf().scale_simple(200, 200, GdkPixbuf.InterpType.BILINEAR)

        except (GLib.Error, AttributeError):
            self.cover = None       # Not a picture after all
            return

        if seek_ui.GTK4:
            picture = Gtk.Picture.new_for_paintable(Gdk.Texture.new_for_pixbuf(pixbuf))
            picture.set_size_request(200, 200)
        else:
            picture = Gtk.Image.new_from_pixbuf(pixbuf)
            picture.show()

        add(self.picture, picture)

    # Choosing #

    def update(self, *_args):

        has_cover = self.cover is not None
        self.in_files.set_sensitive(has_cover)
        self.in_folder.set_sensitive(has_cover)
        self.look_up.set_sensitive(bool(self.files))
        self.undo_button.set_visible(self.undo is not None)
        self.apply_button.set_sensitive(bool(self.files) and (
            has_cover or self.sort.get_active() or any(row[self.CHOSEN] for row in self.store)))

    def on_toggle(self, _renderer, path):
        self.store[path][self.CHOSEN] = not self.store[path][self.CHOSEN]
        self.update()

    def on_edited(self, _renderer, path, text):
        self.store[path][self.BETTER] = " ".join(text.split())

    def on_apply(self, *_args):

        changes = {}

        for row in self.store:
            if row[self.CHOSEN]:
                changes.setdefault(row[self.PATH], {})[row[self.FIELD]] = row[self.BETTER]

        cover = self.cover
        paths = list(self.files)
        # Only files that are on this release get its cover
        on_release = seek_tags.match_tracks(self.files, self.release["tracks"]) if self.release else {}
        in_files = list(on_release) if cover and self.in_files.get_active() else []
        in_folder = {os.path.dirname(path) for path in on_release} if cover and self.in_folder.get_active() else set()
        before = {path: {field: self.files[path][field] for field in fields} for path, fields in changes.items()}

        def work():
            done, covered, saved, problems = {}, [], [], []

            for path in paths:
                try:
                    if path in changes:
                        seek_tags.write(path, changes[path])
                        done[path] = before[path]

                    if path in in_files and seek_tags.set_cover(path, cover):
                        covered.append(path)

                except seek_tags.TagError as error:
                    problems.append(str(error))

            for folder in in_folder:
                path = os.path.join(folder, "cover" + (".png" if cover[1] == "image/png" else ".jpg"))

                try:
                    with open(path, "xb") as handle:        # Never over one that is there
                        handle.write(cover[0])

                    saved.append(path)

                except FileExistsError:
                    pass
                except OSError as error:
                    problems.append(f"the cover could not be saved ({error})")

            return (done, covered, saved), problems

        self._start_work("Writing…")
        self._ask(work, self.on_applied)

    def _start_work(self, text):
        self.message.set_text(text)
        self.apply_button.set_sensitive(False)
        self.undo_button.set_sensitive(False)
        self.look_up.set_sensitive(False)

    def on_applied(self, result, error):

        if error is not None:
            self.message.set_text(f"That did not work: {error}.")
            return

        self.undo, problems = result
        tagged, covered, saved = self.undo
        self._update_sizes()
        text = f"Changed the tags of {len(tagged)} and added the cover to {len(covered)} of {len(self.files)} files."

        if self.sort.get_active():
            moved, problem = self.plugin.downloads.sort(
                {path: transfer for path, transfer in self.transfers.items() if path in self.files}, saved)
            text += f" {problem}." if problem else f" Moved {len(moved)} files." if moved else ""
            self._follow(moved)

        if problems:
            text += " Not everything worked: " + ", ".join(problems) + "."

        if not any(self.undo):
            self.undo = None

        self._finish_work(text)

    def _follow(self, moved):

        def new(path):
            return moved.get(path, path)

        self.transfers = {new(path): transfer for path, transfer in self.transfers.items()}
        self.files = {new(path): tags for path, tags in self.files.items()}
        tagged, covered, saved = self.undo
        self.undo = {new(path): tags for path, tags in tagged.items()}, list(map(new, covered)), list(map(new, saved))

    def _update_sizes(self):
        """Nicotine+ only recognizes a finished file by its size."""

        for path, transfer in self.transfers.items():
            try:
                transfer.size = os.path.getsize(path)
            except OSError:
                pass

    def _finish_work(self, text):

        def done(result, error):
            if error is None:
                self.files = result[0]

            if self.release is not None:
                self.show_changes()

            self.message.set_text(text)
            self.undo_button.set_sensitive(True)
            self.update()
            self.interface.refresh()

        self.read_files(done)

    def on_undo(self, *_args):

        tagged, covered, saved = self.undo
        self.undo = None

        def work():
            problems = []

            for path in {**tagged, **dict.fromkeys(covered)}:
                try:
                    if path in tagged:
                        seek_tags.write(path, tagged[path])

                    if path in covered:
                        seek_tags.set_cover(path, None)

                except seek_tags.TagError as error:
                    problems.append(str(error))

            for path in saved:
                try:
                    os.remove(path)     # Made by this window a moment ago
                except OSError as error:
                    problems.append(str(error))

            return problems

        def done(problems, error):
            self._update_sizes()
            problems = problems or ([str(error)] if error else [])
            self._finish_work("Not everything could be undone: " + ", ".join(problems) + "." if problems
                              else "The tags and covers are as they were.")

        self._start_work("Undoing…")
        self._ask(work, done)
