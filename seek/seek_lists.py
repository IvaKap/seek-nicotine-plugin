# SPDX-FileCopyrightText: 2026 Seek contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Read YouTube playlists, Discogs wantlists, and everything by a label or artist.

Knows nothing about Nicotine+.
"""

import html
import json
import re

from urllib.parse import parse_qs, quote, unquote, urlencode, urljoin, urlparse

import seek_google
import seek_links
import seek_rules

from seek_links import LinkError

TIMEOUT = 20        # Nobody is waiting with a finger on Enter here
MAX_PAGES = 30      # 1500 videos or 3000 records. Nicotine+ would need weeks to search for more.
DEAD_VIDEOS = {"Deleted video", "Private video", ""}


def read(text, discogs_token="", youtube_key="", google_headers=None):
    """google_headers: a function that answers with the proof of being signed in, if somebody is

    {"kind": what to download, "items": [(search, original title)], "total": how many there are}"""

    url = text.strip()
    provider = seek_links.provider(url)

    if provider == "youtube":
        kind = seek_rules.TRACK
        found, total = _playlist(url, youtube_key.strip(), google_headers)
    elif provider == "discogs":
        kind = seek_rules.RELEASE
        found, total = _wantlist(url, discogs_token.strip())
    else:
        raise LinkError("this is not a link to a YouTube playlist or a Discogs wantlist")

    items = {}

    for query, title in found:
        query = seek_links._searchable(query)

        if query:
            items.setdefault(seek_links._key(query) or query, (query, title))

    if not items:
        raise LinkError("there is nothing in this list to search for")

    return {"kind": kind, "items": list(items.values()), "total": total}


def _playlist(url, key, google_headers):

    playlist = parse_qs(urlparse(url).query).get("list", [""])[0]

    if not playlist:
        raise LinkError("this link has no playlist in it. Open the playlist on YouTube and copy the address")

    if playlist == "WL" or playlist.startswith("RD"):
        raise LinkError("YouTube does not share mixes or Watch later. Put the videos in a playlist of your own")

    if playlist == "LL" and google_headers is None:
        raise LinkError("only you can see your Liked videos. Sign in to YouTube first")

    try:
        if google_headers is not None:
            videos, total = _playlist_pages(playlist, google_headers())
        elif key:
            videos, total = _playlist_pages(playlist, {"X-Goog-Api-Key": key})
        else:
            videos, total = _playlist_feed(playlist)

    except LinkError as error:
        if error.status == 404:
            raise LinkError("YouTube does not know this playlist, or it is private. "
                            "Set it to public or unlisted, or sign in to YouTube") from error
        if (google_headers or key) and (reason := seek_google.refusal(error)):
            raise reason from error
        if key and google_headers is None and error.status in {400, 401, 403}:
            raise LinkError("YouTube did not accept the API key in the plugin's settings. "
                            "Correct it, or remove it to read 15 videos without a key. How to get one: "
                            + seek_links.KEYS_GUIDE) from error
        raise

    return [(seek_links.query_from_title(title, channel), title) for title, channel in videos], total


def _playlist_feed(playlist):
    """Needs no key, but YouTube only puts 15 videos in it and does not say how many there are."""

    feed = seek_links._fetch("https://www.youtube.com/feeds/videos.xml?" + urlencode({"playlist_id": playlist}))
    videos = []

    for entry in re.findall(r"<entry>(.*?)</entry>", feed, re.S):
        title, name = (re.search(rf"<{tag}>(.*?)</{tag}>", entry, re.S) for tag in ("title", "name"))
        videos.append((html.unescape(title.group(1)) if title else "", html.unescape(name.group(1)) if name else ""))

    return [video for video in videos if video[0] not in DEAD_VIDEOS], None if len(videos) >= 15 else len(videos)


def _playlist_pages(playlist, headers):

    videos = []
    total = 0
    page = ""

    for _number in range(MAX_PAGES):
        data = seek_links._fetch_json("https://www.googleapis.com/youtube/v3/playlistItems?" + urlencode({
            "part": "snippet", "playlistId": playlist, "maxResults": 50, **({"pageToken": page} if page else {})
        }), headers, timeout=TIMEOUT)
        total = (data.get("pageInfo") or {}).get("totalResults") or total

        for item in data.get("items") or []:
            snippet = item.get("snippet") or {}
            title, channel = (str(snippet.get(name) or "") for name in ("title", "videoOwnerChannelTitle"))

            if channel and title not in DEAD_VIDEOS:
                videos.append((title, channel))

        page = data.get("nextPageToken")

        if not page:
            break

    return videos, total


def _wantlist(url, token):

    parsed = urlparse(url)
    username = re.search(r"/user/([^/]+)", parsed.path)
    username = unquote(username.group(1)) if username else parse_qs(parsed.query).get("user", [""])[0]

    if not username and "wantlist" not in parsed.path:
        raise LinkError("this is not a wantlist. Open your wantlist on Discogs and copy the address")

    headers = _discogs_headers(token)
    found = []

    try:
        # The address of your own wantlist does not say whose it is
        username = username or str(
            seek_links._fetch_json("https://api.discogs.com/oauth/identity", headers).get("username") or "")
        wants, total = _discogs_pages(f"users/{quote(username, safe='')}/wants", "wants", headers)

        for want in wants:
            record = want.get("basic_information") or {}
            artist = seek_links.discogs_artist(record)
            title = " ".join(str(record.get("title") or "").split())
            found.append((seek_links.record_query(artist, title), f"{artist} - {title}"))

    except LinkError as error:
        reason = {401: "Discogs did not accept the token in the plugin's settings",
                  403: f"the wantlist of {username} is private",
                  404: f"Discogs does not know the user {username}"}.get(error.status)

        if reason:
            raise LinkError(reason) from error
        raise

    return found, total


def _discogs_headers(token):

    if not token:
        raise LinkError("Discogs only answers programs with a token. It is free: open "
                        "https://www.discogs.com/settings/developers, choose Generate new token, and paste it into "
                        "Preferences > Plugins > Seek > Settings")

    return {"Authorization": f"Discogs token={token}"}


def _discogs_pages(path, name, headers):
    """Everything in a list on Discogs, and how much there is."""

    found = []
    total = 0

    for page in range(1, MAX_PAGES + 1):
        data = seek_links._fetch_json(
            f"https://api.discogs.com/{path}?per_page=100&page={page}", headers, timeout=TIMEOUT)
        pagination = data.get("pagination") or {}
        total = pagination.get("items") or total
        found += data.get(name) or []

        # Discogs answers with an error, not an empty page, when asked for one too many
        if page >= (pagination.get("pages") or 1):
            break

    return found, total


# Catalogues #


def catalogue(url, discogs_token=""):
    """Everything by a label or artist:

    {"name": "Hyperdub", "url": where it is, "complete": whether this is all of it,
     "releases": [{"artist", "title", "year", "detail", "url", "query"}]}
    """

    url = url.strip()

    if not re.fullmatch(r"https?://\S+", url, re.I) or seek_links.provider(url) == "youtube":
        raise LinkError("paste the address of a label or artist page on Bandcamp or Discogs")

    if seek_links.provider(url) == "discogs":
        result = _discogs_catalogue(url, discogs_token.strip())
    else:
        # Labels can have Bandcamp pages under a name of their own, so any address is worth a look
        result = _bandcamp_catalogue(url)

    if not result["releases"]:
        raise LinkError("there are no releases on this page")

    name = seek_links._key(result["name"])
    own = [release for release in result["releases"] if seek_links._key(release["artist"]) == name]

    if len(own) < len(result["releases"]) / 2:
        for release in own:
            release["artist"] = ""      # A label. Files carry the name of an artist, or none.

    for release in result["releases"]:
        release["query"] = seek_links.record_query(release["artist"], release["title"])

    return result


def _text(markup):
    return " ".join(html.unescape(re.sub(r"<[^>]*>", " ", markup)).split())


def _bandcamp_catalogue(url):

    parsed = urlparse(url)
    home = f"{parsed.scheme.lower()}://{parsed.netloc.lower()}"
    page = seek_links._fetch(home + "/music", timeout=TIMEOUT)

    if "bcbits.com" not in page:
        raise LinkError("this is not a Bandcamp or Discogs page")

    name = re.search(r'property="og:site_name"\s+content="([^"]*)"', page)
    name = html.unescape(name.group(1)).strip() if name else parsed.netloc
    found = []

    # The first 16 are in the page, and the rest in a list for the page to add while scrolling
    for item in re.findall(r"<li[^>]*\bmusic-grid-item\b.*?</li>", page, re.S):
        link = re.search(r'<a href="([^"]*)"', item)
        title = re.search(r'<p class="title">(.*?)(?:<br|</p>)', item, re.S)
        artist = re.search(r'class="artist-override">(.*?)</span>', item, re.S)

        if link and title:
            found.append((_text(artist.group(1)) if artist else "", _text(title.group(1)),
                          html.unescape(link.group(1))))

    rest = re.search(r'data-client-items="([^"]+)"', page)

    if rest:
        try:
            found += [(str(item.get("artist") or ""), str(item.get("title") or ""), str(item.get("page_url") or ""))
                      for item in json.loads(html.unescape(rest.group(1)))]
        except (ValueError, AttributeError) as error:
            raise LinkError("Bandcamp changed its pages, and Seek does not understand this one") from error

    if not found:
        # With only one record, Bandcamp shows that instead of a list
        artist, title = seek_links.bandcamp_record(page)
        found = [(artist, title, "")] if title else []

    releases = {}

    for artist, title, link in found:
        link = urljoin(home, link.partition("?")[0]) if link else home
        releases.setdefault(link, {"artist": artist.strip() or name, "title": title.strip(), "year": None, "detail": "",
                                   "url": link})

    return {"name": name, "url": home, "complete": True,
            "releases": [release for release in releases.values() if release["title"]]}


def _discogs_catalogue(url, token):

    match = re.search(r"/(label|artist)/(\d+)", urlparse(url).path)

    if not match:
        raise LinkError("this is not a label or artist. Open one on Discogs and copy the address")

    kind, number = match.groups()
    headers = _discogs_headers(token)

    try:
        name = seek_links.discogs_name(
            seek_links._fetch_json(f"https://api.discogs.com/{kind}s/{number}", headers, timeout=TIMEOUT).get("name"))
        found, total = _discogs_pages(f"{kind}s/{number}/releases", "releases", headers)

    except LinkError as error:
        reason = {401: "Discogs did not accept the token in the plugin's settings",
                  404: f"Discogs does not know this {kind}",
                  429: "Discogs asks for a break. Try again in a minute"}.get(error.status)

        if reason:
            raise LinkError(reason) from error
        raise

    releases = {}

    for item in found:
        if kind == "artist" and item.get("role", "Main") != "Main":
            continue        # One track on somebody else's compilation

        artist = seek_links.discogs_name(item.get("artist"))
        title = " ".join(str(item.get("title") or "").split())
        year = item.get("year") if isinstance(item.get("year"), int) and item.get("year") else None
        key = seek_links._key(f"{artist} {title}") or title
        known = releases.get(key)

        if known is not None:
            # Another pressing of the same record
            known["year"] = min(filter(None, (known["year"], year)), default=None)
        elif title:
            page = "master" if item.get("type") == "master" else "release"
            details = (item.get("catno") if kind == "label" else item.get("label")), item.get("format")
            releases[key] = {"artist": artist, "title": title, "year": year,
                             "detail": ", ".join(str(detail) for detail in details if detail),
                             "url": f"https://www.discogs.com/{page}/{item.get('id')}"}

    return {"name": name or f"Discogs {kind} {number}", "url": f"https://www.discogs.com/{kind}/{number}",
            "complete": len(found) >= total,
            "releases": sorted(releases.values(), key=lambda release: -(release["year"] or 0))}
