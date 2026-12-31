# SPDX-FileCopyrightText: 2026 Seek contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Turn a YouTube, Bandcamp or Discogs link into words worth searching for."""

import html
import json
import re
import unicodedata

from urllib.error import HTTPError
from urllib.parse import parse_qs, unquote, urlencode, urlparse
from urllib.request import Request, urlopen

USER_AGENT = "SeekPlugin/0.5 (Nicotine+ plugin)"
# The search box waits for the answer, so give up quickly
TIMEOUT = 6
MAX_BYTES = 4 * 1024 * 1024

KEYS_GUIDE = "https://github.com/IvaKap/seek-nicotine-plugin/blob/main/docs/keys.md"
YOUTUBE_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com",
                 "youtu.be", "www.youtu.be"}
DISCOGS_HOSTS = {"discogs.com", "www.discogs.com"}


class LinkError(Exception):
    """The link could not be turned into a search. The message is for the user."""

    status = None       # The number a site answered with, such as 404
    body = b""          # What else it said


def provider(text):
    """'youtube', 'bandcamp', 'discogs', or None for an ordinary search."""

    text = text.strip()

    if not re.fullmatch(r"https?://\S+", text, re.I):
        return None

    try:
        host = (urlparse(text).hostname or "").lower()
    except ValueError:
        return None

    if host in YOUTUBE_HOSTS:
        return "youtube"
    if host in DISCOGS_HOSTS:
        return "discogs"
    if host.endswith(".bandcamp.com"):
        return "bandcamp"
    return None


def resolve(text, discogs_token=""):
    """The search for a link. Raises LinkError with a readable reason."""

    url = text.strip()
    kind = provider(url)

    if kind == "youtube":
        query = _youtube(url)
    elif kind == "bandcamp":
        query = _bandcamp(url)
    elif kind == "discogs":
        query = _discogs(url, discogs_token.strip())
    else:
        raise LinkError("this is not a YouTube, Bandcamp or Discogs link")

    query = _searchable(query)

    if not query:
        raise LinkError("no artist or title was found behind this link")

    return query


def _fetch_bytes(url, headers=None, data=None, timeout=TIMEOUT):
    request = Request(url, headers={"User-Agent": USER_AGENT, **(headers or {})}, data=data)

    try:
        with urlopen(request, timeout=timeout) as response:
            return response.read(MAX_BYTES)
    except Exception as error:
        problem = LinkError(f"the site did not answer ({error})")
        problem.status = getattr(error, "code", None)

        if isinstance(error, HTTPError):
            try:
                problem.body = error.read(MAX_BYTES)
            except Exception:
                pass        # The number has to do

        raise problem from error


def _fetch(url, headers=None, **options):
    return _fetch_bytes(url, headers, **options).decode("utf-8", "replace")


def _fetch_json(url, headers=None, kind=dict, **options):
    try:
        payload = json.loads(_fetch(url, headers, **options))
    except ValueError as error:
        raise LinkError("the site sent an answer Seek does not understand") from error

    return payload if isinstance(payload, kind) else kind()


# Providers #


def _youtube(url):
    parsed = urlparse(url)
    parts = parsed.path.strip("/").split("/")
    video_id = parse_qs(parsed.query).get("v", [""])[0]

    if not video_id and "youtu.be" in parsed.hostname.lower():
        video_id = parts[0]
    elif not video_id and len(parts) > 1 and parts[0] in {"shorts", "live", "embed"}:
        video_id = parts[1]

    if not video_id:
        raise LinkError("this is not a link to a video. For a whole playlist, use Import in the Seek tab")

    data = _fetch_json("https://www.youtube.com/oembed?" + urlencode({
        "url": f"https://www.youtube.com/watch?v={video_id}", "format": "json"
    }))
    return query_from_title(str(data.get("title") or ""), str(data.get("author_name") or ""))


def _bandcamp(url):
    if not re.match(r"/(album|track)/", urlparse(url).path):
        raise LinkError("this is not a link to a Bandcamp track or album. "
                        "For everything by a label or artist, use Catalogues in the Seek tab")

    return _join(*bandcamp_record(_fetch(url)))


def bandcamp_record(page):
    """Artist and title of the one record on a page. Both are empty if there is none."""

    for block in re.findall(r'<script[^>]+application/ld\+json"[^>]*>(.*?)</script>', page, re.S | re.I):
        try:
            data = json.loads(block)
        except ValueError:
            continue

        if isinstance(data, dict) and data.get("@type") in {"MusicAlbum", "MusicRecording"}:
            artist = data.get("byArtist") or {}
            artist = str(artist.get("name") or "") if isinstance(artist, dict) else str(artist)
            return artist, str(data.get("name") or "")

    # The structured data is gone or has changed shape: the page title is "Record, by Artist"
    match = re.search(r'property="og:title"\s+content="([^"]*)"', page)

    if match:
        title, _sep, artist = html.unescape(match.group(1)).rpartition(", by ")
        return artist, title

    return "", ""


def discogs_name(name):
    """Discogs numbers those who share a name, "Burial (2)", and marks other spellings with a star."""
    return re.sub(r"\s*\(\d+\)$", "", str(name or "").rstrip("* ")).strip()


def discogs_artist(record):
    return " ".join(discogs_name(artist.get("name")) for artist in record.get("artists") or [])


def record_query(artist, title):
    """What to search for to find a record. Nobody writes "Various Artists" the same way."""

    title = re.sub(r"\s*\(?\bS/T\b\)?", "", title, flags=re.I) or title       # Self-titled
    return _searchable(_join("" if VARIOUS.fullmatch(artist.strip()) else artist, title))


def _discogs(url, token):
    match = re.search(r"/(release|master)/(\d+)(?:-([^/?#]+))?", urlparse(url).path)

    if not match:
        raise LinkError("this is not a link to a Discogs release. For a wantlist, use Import in the Seek tab")

    kind, number, slug = match.groups()

    if token:
        data = _fetch_json(f"https://api.discogs.com/{kind}s/{number}",
                           {"Authorization": f"Discogs token={token}"})
        return _join(discogs_artist(data), str(data.get("title") or ""))

    if not slug:
        raise LinkError("this Discogs link has no title in it. Copy the address from your browser instead, "
                        "or add a Discogs token in the plugin settings")

    # No account needed: /release/123-Artist-Title already says what it is
    return unquote(slug).replace("-", " ")


# Titles #

NOISE = re.compile(
    r"[(\[]\s*(?:"
    r"official\s*(?:music\s*|lyrics?\s*)?(?:video|audio|visuali[sz]er)?"
    r"|(?:music|lyrics?|dance|performance)\s*video"
    r"|(?:v[ií]deo\s*(?:clip\s*)?|audio\s*|videoclip\s*)oficial|video\s*lyrics?"
    r"|visuali[sz]er|audio\s*only|audio|full\s*stream"
    r"|hd|hq|uhd|4k|8k|1080p?|720p?|full\s*hd"
    r"|free\s*(?:download|dl)|out\s*now|premiere|exclusive|teaser|trailer"
    r"|(?:with\s*)?lyrics?|(?:4k|hd)\s*(?:remaster(?:ed)?|upgrade)"
    r")\s*[)\]]", re.I)
VERSION = re.compile(
    r"\b(mix|remix|rmx|edit|version|dub|vip|instrumental|acapella|extended|radio|club|live"
    r"|remaster(ed)?|reprise|bootleg|refix|rework|flip)\b", re.I)
REMIXER = re.compile(r"[(\[]\s*([^()\[\]]{2,60}?)\s+(?:remix|rmx|edit|rework|refix|flip|bootleg|vip)\s*[)\]]", re.I)
# Soulseek only finds files containing every word, and many file names leave guests out
GUEST = re.compile(r"\s*[(\[]\s*(?:feat|ft|featuring)\b\.?[^)\]]*[)\]]|\s+(?:feat|ft|featuring)\b\.?\s[^(\[]*", re.I)
VARIOUS = re.compile(r"(va|v\.?a\.?|various(\s+artists)?)", re.I)
ARTIST_CHANNEL = re.compile(r"(?:vevo|\s-\s*topic)\s*$", re.I)
SERIES = {
    "boiler room", "hor", "hor berlin", "resident advisor", "ra", "dekmantel", "cercle", "mixmag", "nts",
    "nts radio", "rinse fm", "fabric", "awakenings", "dj mag", "crack magazine", "the lot radio",
    "kiosk radio", "refuge worldwide", "xlr8r", "fact magazine", "beatport", "keep hush"
}


def _key(text):
    text = unicodedata.normalize("NFD", text).encode("ascii", "ignore").decode().lower()
    return " ".join(re.findall(r"[a-z0-9]+", text))


def _tidy(text):
    return " ".join(text.split()).strip(" -_.,;:|·")


def _join(artist, title):
    # Labels often credit their own releases as "Artist - Title"; do not say the artist twice
    if _key(artist) and (_key(title) + " ").startswith(_key(artist) + " "):
        artist = ""

    return "" if not title.strip() else f"{artist} {title}"


def query_from_title(title, channel=""):
    """Search words from a title someone typed by hand, such as a YouTube title."""

    text = re.sub(r"[\u2010-\u2015\u2212]", "-", title)
    text = _tidy(NOISE.sub(" ", text)) or _tidy(title)

    # "01. Artist - Title", but not "4 Hero - Mr Kirk"
    text = re.sub(r"^\d{1,3}\s*[.)\]]\s*(?=\S)", "", text)
    text = re.sub(r"^\d{1,3}\s+-\s+(?=.+\s-\s)", "", text)

    parts = [_tidy(GUEST.sub(" ", part)) for part in re.split(r"\s+-\s+", text)]
    parts = [part for part in parts if part]

    # "Boiler Room - Ben UFO - Live Set": the first part is who uploaded it
    if len(parts) > 1 and not ARTIST_CHANNEL.search(channel):
        first, uploader = _key(parts[0]), _key(channel)

        if first in SERIES or (len(parts) > 2 and first and first == uploader):
            parts = parts[1:]

    if len(parts) == 3:
        # Artist - Album - Title. The album only makes the search narrower.
        parts = [parts[0], parts[2]]

    if not parts:
        return ""

    # A trailing [Label] is not in most file names. A trailing [Remix] is.
    match = re.fullmatch(r"(.*\S)\s*\[([^\[\]]{2,40})\]", parts[-1])

    if match and not VERSION.search(match.group(2)):
        parts[-1] = match.group(1)

    if len(parts) > 1 and VARIOUS.fullmatch(parts[0]):
        remixer = REMIXER.search(parts[-1])
        parts = ([] if remixer is None else [remixer.group(1)]) + parts[1:]

    if len(parts) == 1 and ARTIST_CHANNEL.search(channel):
        return _join(ARTIST_CHANNEL.sub("", channel), parts[0])

    return " ".join(parts)


def _searchable(text):
    """Remove what Nicotine+ would read as search syntax: -exclude, *partial, "phrase"."""

    text = re.sub(r'["“”*]', " ", text)
    text = re.sub(r"(?<!\S)-+", " ", text)
    return " ".join(word for word in text.split() if re.search(r"\w", word))
