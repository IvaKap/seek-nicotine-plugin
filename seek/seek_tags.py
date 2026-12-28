# SPDX-FileCopyrightText: 2026 Seek contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Tags and covers: read them, look up better ones, write them. Knows nothing about Nicotine+."""

import base64
import os
import re
import threading
import time

from collections import Counter
from urllib.parse import quote, urlencode

import mutagen

from mutagen.easyid3 import EasyID3
from mutagen.flac import Picture
from mutagen.id3 import APIC, ID3
from mutagen.mp4 import MP4, MP4Cover

import seek_links

from seek_links import LinkError
from seek_rules import words

FIELDS = {"title": "Title", "artist": "Artist", "album": "Album", "albumartist": "Album artist", "date": "Year",
          "tracknumber": "Track", "discnumber": "Disc"}
TIMEOUT = 15


class TagError(Exception):
    """The message is for the user."""


# Files #


def _open(path):

    try:
        audio = mutagen.File(path, easy=True)
    except Exception as error:
        raise TagError(f"{os.path.basename(path)} could not be read ({error})") from error

    if audio is None:
        raise TagError(f"{os.path.basename(path)} is not a kind of file that can be tagged")

    if audio.tags is None:
        try:
            audio.add_tags()
        except Exception as error:
            raise TagError(f"{os.path.basename(path)} cannot hold tags") from error

    tags = audio.tags

    if isinstance(tags, ID3):
        # WAV and AIFF. Give them the same simple names as the rest.
        tags = EasyID3()
        tags._EasyID3__id3 = audio.tags

    return audio, tags


def read(path):
    """{field: text}, with an empty text for what is not there"""

    _audio, tags = _open(path)
    found = {}

    for field in FIELDS:
        try:
            found[field] = str((tags.get(field) or [""])[0]).strip()
        except (KeyError, ValueError, TypeError):
            found[field] = ""

    return found


def write(path, changes):
    """Change these fields and leave the others alone. An empty text removes a field."""

    audio, tags = _open(path)

    try:
        for field, value in changes.items():
            if value:
                tags[field] = [value]
            elif field in tags:
                del tags[field]

        audio.save()

    except Exception as error:
        raise TagError(f"{os.path.basename(path)} could not be changed ({error})") from error


def _vorbis_picture(data, mime):
    picture = Picture()
    picture.data, picture.mime, picture.type = data, mime, 3     # 3 is the front cover
    return picture


def set_cover(path, cover):
    """Put a cover, as (data, mime), into a file without one. None takes it out again. Returns whether it did."""

    try:
        audio = mutagen.File(path)

        if audio is None:
            return False

        if audio.tags is None:
            audio.add_tags()

        if hasattr(audio, "add_picture"):                   # FLAC
            if cover and audio.pictures:
                return False

            audio.clear_pictures()

            if cover:
                audio.add_picture(_vorbis_picture(*cover))

        elif isinstance(audio.tags, ID3):                   # MP3, WAV, AIFF
            if cover and audio.tags.getall("APIC"):
                return False

            audio.tags.delall("APIC")

            if cover:
                audio.tags.add(APIC(encoding=3, mime=cover[1], type=3, desc="Cover", data=cover[0]))

        elif isinstance(audio, MP4):
            if cover and audio.get("covr"):
                return False

            audio.pop("covr", None)

            if cover:
                kind = MP4Cover.FORMAT_PNG if cover[1] == "image/png" else MP4Cover.FORMAT_JPEG
                audio["covr"] = [MP4Cover(cover[0], imageformat=kind)]

        elif type(audio).__name__ in {"OggVorbis", "OggOpus"}:
            if cover and audio.get("metadata_block_picture"):
                return False

            audio.pop("metadata_block_picture", None)

            if cover:
                audio["metadata_block_picture"] = [base64.b64encode(_vorbis_picture(*cover).write()).decode()]

        else:
            return False

        audio.save()
        return True

    except Exception as error:
        raise TagError(f"the cover could not be put into {os.path.basename(path)} ({error})") from error


# Folders #


def safe_name(text):
    """A folder name that every system, DJ player and USB stick accepts."""
    text = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", text)
    return " ".join(text.split()).strip(". ")[:120].strip(". ")


def folder_for(tags):
    """Artist/Year - Album for the files of one download, or None if their tags do not say."""

    def usual(field):
        found = Counter(tag[field] for tag in tags if tag.get(field))
        return found.most_common(1)[0][0] if found else ""

    album = usual("album")
    artists = {tag["artist"].casefold() for tag in tags if tag.get("artist")}
    artist = usual("albumartist") or (usual("artist") if len(artists) == 1 else "Various Artists" if artists else "")
    year = re.match(r"(?:19|20)\d\d", usual("date"))
    folder = f"{year.group()} - {album}" if year else album

    if not safe_name(artist) or not safe_name(album):
        return None

    return os.path.join(safe_name(artist), safe_name(folder))


# MusicBrainz #

_turn = threading.Lock()


def _musicbrainz(path, **parameters):

    for attempt in range(4):
        with _turn:
            time.sleep(1.1 if attempt == 0 else 3)     # It allows one question a second

        try:
            return seek_links._fetch_json(
                f"https://musicbrainz.org/ws/2/{path}?" + urlencode({"fmt": "json", **parameters}), timeout=TIMEOUT)

        except LinkError as error:
            if error.status == 404:
                return {}

            if attempt == 3:
                raise LinkError("MusicBrainz is too busy to answer right now. Try again later"
                                if error.status == 503 else f"MusicBrainz did not answer ({error})") from error

    return {}


def _credit(entity):
    return "".join(f"{part.get('name') or ''}{part.get('joinphrase') or ''}"
                   for part in entity.get("artist-credit") or ())


def _quoted(text):
    return '"' + " ".join(re.sub(r'["\\]', " ", text).split()) + '"'


def find_releases(artist, album, track_count):
    """What MusicBrainz knows under this name, the likeliest first: {"id", "name", "tracks"}"""

    album = re.sub(r"\s*\[[^\]]*\]", "", album).strip()
    query = " AND ".join(f"{field}:{_quoted(text)}" for field, text in (("release", album), ("artist", artist)) if text)

    if not album:
        raise LinkError("fill in the album first")

    found = []

    for release in _musicbrainz("release/", query=query, limit=15).get("releases") or []:
        # Below this it is usually something else that shares a word
        if int(release.get("score") or 0) < 70:
            continue

        count = release.get("track-count") or 0
        labels = [(label.get("label") or {}).get("name") for label in release.get("label-info") or []]
        formats = dict.fromkeys(medium.get("format") for medium in release.get("media") or [])
        details = [(release.get("date") or "")[:4], *formats, next(filter(None, labels), ""), f"{count} tracks"]
        found.append({"id": release["id"], "tracks": count, "name": f"{_credit(release)} - {release.get('title')}  ("
                      + ", ".join(detail for detail in details if detail) + ")"})

    return sorted(found, key=lambda release: abs(release["tracks"] - track_count))


def read_release(release_id):
    """{"title", "artist", "date", "tracks": [{"title", "artist", "number", "disc"}]}"""

    data = _musicbrainz("release/" + quote(release_id), inc="artist-credits recordings")
    media = data.get("media") or []
    artist = _credit(data)
    return {
        "title": data.get("title") or "", "artist": artist, "date": (data.get("date") or "")[:4],
        "tracks": [{"title": track.get("title") or "", "artist": _credit(track) or artist,
                    "number": track.get("position") or 0, "disc": disc if len(media) > 1 else 0}
                   for disc, medium in enumerate(media, start=1) for track in medium.get("tracks") or []]
    }


def match_tracks(files, tracks):
    """Which track each file is: {path: track}. files: {path: tags}. Files that fit none are left out."""

    def number(path):
        found = re.match(r"\d+", files[path]["tracknumber"]) or re.match(r"\s*(\d{1,2})\b", os.path.basename(path))
        return int(found.group()) if found else None

    def disc(path):
        found = re.match(r"\d+", files[path]["discnumber"])
        return int(found.group()) if found else None

    def is_title(track, path):
        title = words(track["title"])
        names = (words(files[path]["title"]), words(os.path.splitext(os.path.basename(path))[0]))
        return bool(title) and any(title == name[index:index + len(title)]
                                   for name in names for index in range(len(name)))

    matches = {}
    left = list(tracks)

    # A title says more than a number, and a long one more than a short one
    for with_number in (True, False):
        for track in sorted(left, key=lambda track: -len(track["title"])):
            for path in files:
                if (path not in matches and is_title(track, path)
                        and (not with_number or number(path) == track["number"])
                        and disc(path) in (None, track["disc"] or disc(path))):
                    matches[path] = track
                    left.remove(track)
                    break

    if len(files) == len(tracks):
        # The whole release, so the numbers can be trusted for what is left
        for path in files:
            track = next((track for track in left if track["number"] == number(path)
                          and disc(path) in (None, track["disc"] or disc(path))), None)

            if path not in matches and track is not None:
                matches[path] = track
                left.remove(track)

    return matches


def propose(files, release):
    """What to change: [(path, field, now, better)]"""

    changes = []

    for path, track in match_tracks(files, release["tracks"]).items():
        better = {"title": track["title"], "artist": track["artist"], "album": release["title"],
                  "albumartist": release["artist"], "date": release["date"], "tracknumber": str(track["number"] or ""),
                  "discnumber": str(track["disc"] or "")}

        for field, value in better.items():
            now = files[path][field]

            if field in {"tracknumber", "discnumber"} and re.sub(r"^0+|/.*", "", now) == value:
                continue        # 02/13 is fine

            if field == "date" and now.startswith(value):
                continue        # And so is a more exact date

            if value and now != value:
                changes.append((path, field, now, value))

    return sorted(changes, key=lambda change: (os.path.basename(change[0]), list(FIELDS).index(change[1])))


# Covers #


def find_cover(release_id, artist, album):
    """(data, mime), or None"""

    try:
        data = seek_links._fetch_bytes(f"https://coverartarchive.org/release/{quote(release_id)}/front-500",
                                       timeout=TIMEOUT)
    except LinkError:
        data = _deezer_cover(artist, album)

    mime = "image/jpeg" if data[:2] == b"\xff\xd8" else "image/png" if data[:4] == b"\x89PNG" else None
    return (data, mime) if mime else None


def _deezer_cover(artist, album):

    try:
        found = seek_links._fetch_json("https://api.deezer.com/search/album?" + urlencode({
            "q": f"{artist} {album}", "limit": 5}), timeout=TIMEOUT)

        for record in found.get("data") or []:
            # It would rather show something else than nothing
            if (words(record.get("title") or "") == words(album)
                    and set(words((record.get("artist") or {}).get("name") or "")) & set(words(artist))):
                return seek_links._fetch_bytes(record["cover_big"], timeout=TIMEOUT)

    except (LinkError, KeyError, TypeError):
        pass

    return b""
