# SPDX-FileCopyrightText: 2026 Seek contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Which search result, if any, is the one a wish asks for. Knows nothing about Nicotine+."""

import re
import unicodedata

from collections import Counter

from seek_spectrum import LOSSLESS, LOSSY

TRACK = "One track"
RELEASE = "Whole release"
NOTHING = "Nothing"
KINDS = (TRACK, RELEASE, NOTHING)

BITRATE, DURATION, VBR, _ENCODER, SAMPLE_RATE, BIT_DEPTH = range(6)     # Soulseek's numbers for file attributes

# "Artist Title" does not ask for "Artist - Title (Someone Remix)"
VERSIONS = {"remix", "remixes", "remixed", "rmx", "edit", "rework", "bootleg", "vip", "live", "instrumental",
            "acapella", "dub", "karaoke", "tribute", "preview", "snippet"}


def words(text):
    """Lower case, without accents or punctuation: "Röyksopp – Don't" is royksopp, dont."""

    text = unicodedata.normalize("NFKD", re.sub(r"['’`]", "", text))
    text = "".join(character for character in text if not unicodedata.combining(character))
    return re.findall(r"[^\W_]+", text.casefold())


def is_named(name, parents, wanted, unwanted=(), partial=False):
    """Whether a file or folder is what the wish names, and not merely near it.

    Soulseek matches the whole path, so "Digit Red Shape" also finds every other track on
    the Red Shape EP. A wish reads "artist title", so only its first words may come from
    the folders above. The rest has to be in the name itself.
    """

    name = words(name)
    everything = words(parents) + name

    if partial:     # The wish has a *word in it
        def has(word, text):
            return any(word in other for other in text)
    else:
        def has(word, text):
            return word in text

    if not wanted or not all(has(word, everything) for word in wanted):
        return False

    if any(has(word, everything) for word in unwanted):
        return False

    if VERSIONS.intersection(name).difference(wanted):
        return False

    in_name = [has(word, name) for word in wanted]
    return in_name[-1] and in_name == sorted(in_name)


def extension(path):
    name, dot, ending = path.rpartition(".")
    return (dot + ending).lower() if name else ""


def real_kbps(path, size, attributes):
    """The bitrate a file has room for, if that is far less than it claims. Otherwise None.

    This only catches a wrong claim. An MP3 that was turned into a bigger MP3 is as big as it
    says, and only listening or a spectrum gives it away.
    """

    attributes = attributes or {}
    seconds = attributes.get(DURATION) or 0

    if seconds < 30 or not size:
        return None     # Too short to judge: covers and tags take up space too

    real = size * 8 / seconds / 1000

    if extension(path) in LOSSLESS:
        rate, depth = attributes.get(SAMPLE_RATE), attributes.get(BIT_DEPTH)
        # Music hardly ever compresses to less than a third. A quiet or mono recording can.
        lowest = rate * depth * 2 / 1000 * 0.3 if rate and depth else 400
    else:
        claimed = attributes.get(BITRATE) or 0
        lowest = claimed * (0.78 if attributes.get(VBR) else 0.85) if claimed >= 160 else 0

    return round(real) if real < lowest else None


# Nicotine+ asks before it downloads a folder with more files than this
MOST_FILES = 100


def rest_of_release(files, shown):
    """What to download from a folder, when a search showed these paths of a release in it.

    People also keep thousands of loose songs in one folder. Then nothing in it belongs to the release
    except what the search showed. files: (path, size, attributes) for everything in the folder.
    """

    music = [path for path, _size, _attributes in files if extension(path) in LOSSLESS or extension(path) in LOSSY]

    if len(files) > MOST_FILES or 2 * len(set(music) & set(shown)) < len(music):
        return []

    return files


def is_good_enough(path, size, attributes, lossless_only, lowest_kbps):

    if real_kbps(path, size, attributes) is not None:
        return False

    if extension(path) in LOSSLESS:
        return True

    if lossless_only or extension(path) not in LOSSY:
        return False

    # About a quarter of all results do not say. Without a number there is nothing to go on.
    return (attributes or {}).get(BITRATE, 0) >= lowest_kbps


def find_copies(username, results, kind, wanted, unwanted=(), partial=False, lossless_only=False, lowest_kbps=320):
    """Every copy in one person's results that answers the wish.

    results: (path, size, attributes) for each file.
    """

    folders = {}

    for path, size, attributes in results:
        if extension(path) in LOSSLESS or extension(path) in LOSSY:
            folders.setdefault(path.rpartition("\\")[0], []).append((path, size, attributes))

    copies = []

    for folder, files in folders.items():
        good = [file for file in files if is_good_enough(*file, lossless_only, lowest_kbps)]

        if kind == TRACK:
            picked = [[file] for file in good
                      if is_named(file[0].rpartition("\\")[2].rpartition(".")[0], folder, wanted, unwanted, partial)]
        else:
            # ponytail: a release split into CD1 and CD2 folders is not found, because neither
            # folder carries the name. Looking at the folder above would fix it.
            parents, _separator, name = folder.rpartition("\\")
            complete = 1 < len(files) <= MOST_FILES and len(good) == len(files)
            picked = [files] if complete and is_named(name, parents, wanted, unwanted, partial) else []

        for files_picked in picked:
            copies.append({
                "username": username,
                "kind": kind,
                "source": folder if kind == RELEASE else files_picked[0][0],
                "files": files_picked,
                "lossless": all(extension(path) in LOSSLESS for path, _size, _attributes in files_picked)
            })

    return copies


def best_first(copies, trust):
    """Lossless, then someone who can send it now, then someone who delivered before.

    trust(username): above zero for people who usually deliver, below for those who usually do not.
    """

    if copies and copies[0]["kind"] == RELEASE:
        # Most people have all of it. Whoever has fewer files has an incomplete copy.
        sizes = Counter(len(copy["files"]) for copy in copies)
        usual = max(sizes, key=lambda size: (sizes[size], size))
        copies = [copy for copy in copies if len(copy["files"]) >= usual]

    return sorted(copies, reverse=True, key=lambda copy: (
        copy["lossless"], copy["free"], trust(copy["username"]), -copy["queue"], copy["speed"]))


# Best picks #

# What people add to the name of a folder or file
EXTRAS = re.compile(
    r"[\[({][^\])}]*[\])}]|\b(?:(?:19|20)\d\d|flac|mp3|wav|aiff|web|vinyl|320|v0|24bit|16bit|24-96)\b", re.I)


def track_title(path):
    """The title in a file name, as good as it gets: "03 - Burial - Archangel (Original Mix).flac" is archangel."""

    name = path.rpartition("\\")[2].rpartition(".")[0].replace("_", " ")
    name = re.sub(r"\((?:original(?: mix)?|feat[^)]*|ft[^)]*)\)", " ", name, flags=re.I)
    # [HDB013] is the label's number, but [Someone Remix] is another track
    name = re.sub(r"\[[^\]]*\]", lambda match: match[0] if VERSIONS.intersection(words(match[0])) else " ", name)

    if re.match(r"[a-d]?\d+-\S+$", name, re.I):       # 03-burial-archangel
        name = name.replace("-", " - ")

    title = [part for part in re.split(r"\s+-\s+", name) if part.strip()][-1:]
    return " ".join(words(re.sub(r"^\s*[a-d]?\d{1,2}[\s.)-]+(?=\S)", "", title[0], flags=re.I))) if title else ""


def record_title(folder):
    """The same for a folder: "Burial - Untrue (2007) [FLAC]" is untrue."""

    name = EXTRAS.sub(" ", folder.rstrip("\\").rpartition("\\")[2].replace("_", " "))
    parts = [" ".join(words(part)) for part in re.split(r"\s+-\s+|\s+-$|^-\s+", name)]
    return ([part for part in parts if part] or [""])[-1]


def _most_common(copies, title):
    """The copies of whatever most people have. That is what the search was for."""

    groups = {}

    for copy in copies:
        groups.setdefault(title(copy["source"]), []).append(copy)

    groups.pop("", None)
    return max(groups.values(), key=lambda group: len({copy["username"] for copy in group}), default=[])


def best_picks(files, wanted, trust, lossless_only=False, lowest_kbps=320):
    """The copies worth a look before scrolling through hundreds: {what it is best at: copy}"""

    folders = {}
    tracks = []

    for file in files:
        path = file["path"]

        if extension(path) not in LOSSLESS and extension(path) not in LOSSY:
            continue

        is_good = is_good_enough(path, file["size"], file["attributes"], lossless_only, lowest_kbps)
        folders.setdefault((file["username"], path.rpartition("\\")[0]), []).append((file, is_good))

        if is_good:
            tracks.append(_copy(TRACK, path, [file]))

    releases = [_copy(RELEASE, folder, [file for file, _is_good in found]) for (_username, folder), found
                in folders.items() if len(found) <= MOST_FILES and all(is_good for _file, is_good in found)
                and len({track_title(file["path"]) for file, _is_good in found}) > 1]

    # A release is not always called like the search, but a folder that shares no word with it is a pile of songs
    releases = [copy for copy in releases if set(words(" ".join(copy["source"].split("\\")[-2:]))) & set(wanted)]

    if len(wanted) > 1:
        # The words may also match the folder of something else
        def fits(copy):
            folder, _separator, name = copy["source"].rpartition("\\")
            return is_named(name.rpartition(".")[0] if copy["kind"] == TRACK else name, folder, wanted)

        tracks = list(filter(fits, tracks)) or tracks
        releases = list(filter(fits, releases)) or releases

    picks = {}
    tracks = best_first(_most_common(tracks, track_title), trust)
    releases = best_first(_most_common(releases, record_title), trust)

    if tracks:
        def wait(copy):
            return not copy["free"], copy["queue"], copy["files"][0][1] / max(1, copy["speed"])

        picks["Best overall"] = tracks[0]
        fastest = min(tracks, key=wait)

        if wait(fastest) < wait(tracks[0]):
            picks["Fastest"] = fastest

    if releases:
        picks["Whole release"] = releases[0]

    return picks


def _copy(kind, source, files):
    return {
        "username": files[0]["username"], "kind": kind, "source": source,
        "files": [(file["path"], file["size"], file["attributes"]) for file in files],
        "lossless": all(extension(file["path"]) in LOSSLESS for file in files),
        "free": files[0]["free"], "queue": files[0]["queue"], "speed": files[0]["speed"]
    }
