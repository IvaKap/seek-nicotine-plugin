# SPDX-FileCopyrightText: 2026 Seek contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""The window that turns a playlist or wantlist into wishes."""

import re

from gi.repository import GLib, Gtk, Pango

from pynicotine.core import core
from pynicotine.events import events
from pynicotine.utils import open_uri

import seek_links
import seek_lists
import seek_rules
import seek_ui

from seek_ui import add

HELP = ("Paste a link to a YouTube playlist or a Discogs wantlist. You can look through everything before it is "
        "added to your wishlist.")


class ImportWindow:

    CHOSEN, SEARCH, ORIGINAL, IS_NEW = range(4)

    def __init__(self, review):

        self.review = review
        self.plugin = plugin = review.plugin
        self.kind = seek_rules.TRACK
        self.note = ""
        self.request = 0        # Answers to earlier questions are ignored

        self.window = Gtk.Window(title="Import Wishes", transient_for=review.window.widget, destroy_with_parent=True)
        self.window.set_default_size(760, 540)
        seek_ui.on_close(self.window, plugin.safely(self.on_close))

        self.entry = Gtk.Entry(placeholder_text="https://", hexpand=True, visible=True)
        self.entry.connect("activate", plugin.safely(self.on_look_up))
        look_up = self._button("_Look Up", self.on_look_up)
        top = Gtk.Box(spacing=6, visible=True)
        add(top, self.entry, look_up)

        # Private playlists
        self.playlists = Gtk.ComboBoxText(hexpand=True, visible=False)
        self.playlists.connect("changed", plugin.safely(self.on_playlist))
        self.sign_in_button = self._button("_Sign In to YouTube", self.on_sign_in)
        self.sign_out_button = self._button("Sign _Out", self.on_sign_out)
        youtube = Gtk.Box(spacing=6, visible=True)
        add(youtube, self.sign_in_button, self.playlists, self.sign_out_button)

        self.message = Gtk.Label(wrap=True, xalign=0, visible=True)
        self.say(HELP)

        self.store = Gtk.ListStore(bool, str, str, bool)
        view = Gtk.TreeView(model=self.store, visible=True)

        toggle = Gtk.CellRendererToggle()
        toggle.connect("toggled", plugin.safely(self.on_toggle))
        view.append_column(Gtk.TreeViewColumn("", toggle, active=self.CHOSEN, activatable=self.IS_NEW))

        for title, column_id in (("Will search for (click to change)", self.SEARCH), ("Original title", self.ORIGINAL)):
            renderer = Gtk.CellRendererText(ellipsize=Pango.EllipsizeMode.END, ypad=4)
            column = Gtk.TreeViewColumn(title, renderer, text=column_id, sensitive=self.IS_NEW)
            column.set_resizable(True)
            column.set_fixed_width(340)
            column.set_expand(True)
            view.append_column(column)

            if column_id == self.SEARCH:
                column.add_attribute(renderer, "editable", self.IS_NEW)
                renderer.connect("edited", plugin.safely(self.on_edited))

        self.add_button = self._button("_Add", self.on_add)
        self.add_button.get_style_context().add_class("suggested-action")
        self.time = Gtk.Label(wrap=True, xalign=0, hexpand=True, visible=True)
        bottom = Gtk.Box(spacing=6, visible=True)
        add(bottom, self._button("Select A_ll", self.on_select, True),
            self._button("Select _None", self.on_select, False), self.time, self.add_button)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_top=18, margin_bottom=18,
                      margin_start=18, margin_end=18, visible=True)
        add(box, top, youtube, self.message, review._scrolled(view, vexpand=True), bottom)

        if seek_ui.GTK4:
            self.window.set_child(box)
        else:
            self.window.add(box)

        self.update()
        self.show_sign_in()
        self.window.present()

        if plugin.google.is_signed_in():
            self.read_playlists()

    def _button(self, text, function, *args):
        button = Gtk.Button(label=text, use_underline=True, visible=True)
        button.connect("clicked", self.plugin.safely(function), *args)
        return button

    def say(self, text):
        # Addresses can be clicked
        text = GLib.markup_escape_text(text)
        self.message.set_markup(re.sub(r"https://[^\s,]*[^\s,.]", lambda match: f'<a href="{match[0]}">{match[0]}</a>', text))

    def on_close(self, *_args):
        self.request += 1
        self.plugin.google.cancel()
        self.review.importer = None

    # Looking up #

    def on_look_up(self, *_args):

        link = self.entry.get_text().strip()

        if not link:
            return

        self.request += 1
        request = self.request
        settings = self.plugin.settings
        token, key = settings["discogs_token"], settings["youtube_key"]
        google = self.plugin.google
        headers = (lambda: google.headers(*self._client())) if google.is_signed_in() else None
        self.store.clear()
        self.say("Reading the list…")
        self.update()
        self.plugin.in_background(lambda: seek_lists.read(link, token, key, headers),
                                  lambda result, error: self.on_answer(request, result, error))

    def on_answer(self, request, result, error):

        if request != self.request:
            return

        if error is not None:
            self.say(f"That did not work: {error}.")
            return

        self.kind = result["kind"]
        known = {seek_links._key(wish) for wish in self.plugin.wishes.names()}

        for query, title in result["items"]:
            is_new = seek_links._key(query) not in known
            self.store.append([is_new, query, title, is_new])

        found = len(self.store)
        old = sum(not row[self.IS_NEW] for row in self.store)
        text = f"Found {found}. Seek will look for " + (
            "one track each." if self.kind == seek_rules.TRACK else "the whole release each.")

        if result["total"] is None:
            text += (" YouTube only shows 15 videos without a key. For the whole playlist, sign in, or add a free "
                     "YouTube API key in Preferences > Plugins > Seek > Settings. How to get one: "
                     + seek_links.KEYS_GUIDE)
        elif result["total"] > found:
            text += f" The list has {result['total']}: the others are repeated, unavailable or past the limit."

        if old:
            text += f" {old} already on your wishlist."

        self.say(text)
        self.update()

    # Private playlists #

    def _client(self):
        settings = self.plugin.settings
        return settings["google_client_id"].strip(), settings["google_client_secret"].strip()

    def show_sign_in(self):
        is_signed_in = self.plugin.google.is_signed_in()
        self.sign_in_button.set_visible(not is_signed_in)
        self.playlists.set_visible(is_signed_in)
        self.sign_out_button.set_visible(is_signed_in)

    def on_sign_in(self, *_args):

        client = self._client()

        if not all(client):
            self.say("Google wants every program to be registered before it may see private playlists, and Seek is too "
                     "small for that. You can register it for yourself in about five minutes, for free. These are the "
                     f"steps: {seek_links.KEYS_GUIDE}\n\nFor playlists that are public or unlisted, just paste the "
                     "link.")
            return

        self.request += 1
        request = self.request
        self.say("Your browser opens. Agree there, and come back.")
        open_page = self.plugin.safely(open_uri)
        self.plugin.in_background(
            lambda: self.plugin.google.sign_in(*client, lambda url: events.invoke_main_thread(open_page, url)),
            lambda _result, error: self.on_signed_in(request, error))

    def on_signed_in(self, request, error):

        if request != self.request:
            return

        self.show_sign_in()

        if error is not None:
            self.say(f"That did not work: {error}.")
            return

        self.read_playlists()

    def read_playlists(self):

        self.request += 1
        request = self.request
        client = self._client()
        self.say("Reading your playlists…")
        self.plugin.in_background(lambda: self.plugin.google.playlists(*client),
                                  lambda result, error: self.on_playlists(request, result, error))

    def on_playlists(self, request, playlists, error):

        if request != self.request:
            return

        if error is not None:
            self.sign_in_button.set_visible(True)       # Usually that helps
            self.say(f"That did not work: {error}.")
            return

        self.playlists.remove_all()

        for playlist, name in playlists:
            self.playlists.append(playlist, name)

        self.say("Choose one of your playlists, or paste a link.")

    def on_playlist(self, *_args):

        playlist = self.playlists.get_active_id()

        if playlist:
            self.entry.set_text(f"https://www.youtube.com/playlist?list={playlist}")
            self.on_look_up()

    def on_sign_out(self, *_args):

        def done(_result, error):
            if self.review.importer is self:
                self.show_sign_in()
                self.say("Signed out." if error is None else
                         "Signed out here, but Google could not be told. You can remove the permission yourself at "
                         "https://myaccount.google.com/connections")

        self.request += 1
        self.playlists.remove_all()
        self.plugin.in_background(self.plugin.google.sign_out, done)

    # Choosing #

    def update(self):

        chosen = sum(row[self.CHOSEN] for row in self.store)
        self.add_button.set_sensitive(chosen > 0)
        self.add_button.set_label(f"_Add {chosen} to Wishlist" if chosen else "_Add to Wishlist")

        if not chosen:
            self.time.set_text("")
            return

        # The server says how often. It is 12 minutes for nearly everybody.
        minutes = (core.search.wishlist_interval or 720) / 60
        wishes = len(self.plugin.wishes.names()) + chosen
        hours = wishes * minutes / 60
        self.time.set_text(f"Nicotine+ searches for one wish every {minutes:.0f} minutes, so all {wishes} take about "
                           + (f"{hours / 24:.0f} days." if hours >= 48 else f"{max(1, round(hours))} hours."))

    def on_toggle(self, _renderer, path):
        self.store[path][self.CHOSEN] = not self.store[path][self.CHOSEN]
        self.update()

    def on_edited(self, _renderer, path, text):

        text = " ".join(text.split())

        if text:
            self.store[path][self.SEARCH] = text

    def on_select(self, _button, chosen):

        for row in self.store:
            row[self.CHOSEN] = chosen and row[self.IS_NEW]

        self.update()

    def on_add(self, *_args):

        added = self.plugin.wishes.add([row[self.SEARCH] for row in self.store if row[self.CHOSEN]], self.kind)
        self.store.clear()
        self.update()
        self.say(f"Added {added} to your wishlist." + (
            "" if self.plugin.settings["auto_download"] else
            " To have them downloaded, turn on Download my wishes automatically at the top of the Seek tab."))
        self.review.refresh()
