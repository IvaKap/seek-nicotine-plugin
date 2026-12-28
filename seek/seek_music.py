# SPDX-FileCopyrightText: 2026 Seek contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Which records somebody has already, going by the names of folders and files. Knows nothing about Nicotine+."""

import os
import re

from seek_links import VARIOUS
from seek_rules import EXTRAS, extension, words
from seek_spectrum import AUDIO

# "Shell of Light EP" is often just called Shell of Light
KINDS_OF_RECORD = {"ep", "lp", "album", "single"}


class Music:

    def __init__(self):
        self.entries = {}       # (words in the name, words in the name and the folders above)
        self.by_word = {}       # word: the entries with that word in the name

    def add(self, path):
        """A folder or an audio file, with / or \\ between the parts."""

        parts = [part for part in re.split(r"[\\/]", path) if part][-3:]

        if not parts:
            return

        if extension(parts[-1]) in AUDIO:
            parts[-1] = parts[-1].rpartition(".")[0]

        name = frozenset(words(parts[-1]))
        everything = name.union(*(words(part) for part in parts[:-1]))
        entry = (name, everything, frozenset(words(EXTRAS.sub(" ", parts[-1]))))

        if entry not in self.entries:
            self.entries[entry] = True

            for word in name:
                self.by_word.setdefault(word, set()).add(entry)

    def add_folder(self, path):

        for folder, _folders, files in os.walk(path):
            music = [name for name in files if extension(name) in AUDIO and not name.startswith("._")]

            if music:
                self.add(folder)

                for name in music:
                    self.add(os.path.join(folder, name))

    def has(self, artist, title):

        title = set(words(re.sub(r"\([^)]*\)|\[[^\]]*\]", " ", title)) or words(title))
        title = title - KINDS_OF_RECORD or title
        artist = set() if VARIOUS.fullmatch(artist.strip()) else set(words(artist))

        if not title or (not artist and len(title) < 2):
            return False        # "Various - Untitled" could be anything

        found = set.intersection(*(self.by_word.get(word, set()) for word in title))

        if title <= artist:
            # A record named after the artist. Every folder of theirs has that name in it.
            return any(bare == title for _name, _everything, bare in found)

        return any(artist <= everything for _name, everything, _bare in found)
