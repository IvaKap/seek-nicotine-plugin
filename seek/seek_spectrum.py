# SPDX-FileCopyrightText: 2026 Seek contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Look at how high the sound in a file reaches, and say what that suggests.

MP3 and similar formats throw away the highest frequencies, and the lower the
bitrate, the more they throw away. Turning such a file into FLAC, or into a
bigger MP3, does not bring them back, so the missing top gives it away.

This is evidence and never proof: old, quiet or dark recordings have little up
there to begin with. Nothing in here may call a file fake.

Nicotine+ does not come with numpy, so this only uses the standard library.
"""

import array
import cmath
import math
import operator
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import wave
import zlib

LOSSLESS = {".flac", ".wav", ".aiff", ".aif", ".aifc", ".ape", ".wv", ".tta", ".alac"}
LOSSY = {".mp3", ".m4a", ".aac", ".ogg", ".opus", ".wma", ".mp2", ".mpc"}
AUDIO = LOSSLESS | LOSSY

FFT_SIZE = 4096
WINDOWS = 720              # Moments looked at, spread across the file. Must be even.
WIDTH, HEIGHT = 720, 720   # Size of the picture
MAX_SECONDS = 900          # Enough of a long mix. An encoder treats all of it alike.
RANGE_DB = 100

# Measured on 39 real recordings and 39 MP3 and AAC copies of them. At 30 dB, 36 of the copies are
# noticed and 1 real recording is suspected. Real ones often fall this steeply above CD_LIMIT,
# where CDs are filtered anyway.
CLIFF_DB = 30
CD_LIMIT = 20700

GOOD, UNSURE, SUSPECT = "good", "unsure", "suspect"


class SpectrumError(Exception):
    """The file could not be checked. The message is for the user."""


def is_audio(path):
    return os.path.splitext(path)[1].lower() in AUDIO


def check(path):
    """Read a file and return the finding, with the picture as PNG data."""

    extension = os.path.splitext(path)[1].lower()

    if extension not in AUDIO:
        raise SpectrumError("this is not a music file")

    folder = tempfile.mkdtemp(prefix="seek-")

    try:
        decoded = os.path.join(folder, "audio.wav")
        _decode(path, decoded)

        with wave.open(decoded, "rb") as audio:
            rate = audio.getframerate()
            seconds = audio.getnframes() / rate
            columns = _spectra(audio)

    except (wave.Error, EOFError, OSError) as error:
        raise SpectrumError(f"the file could not be read ({error})") from error

    finally:
        shutil.rmtree(folder, ignore_errors=True)

    # The limits below were measured on every other moment. The rest are there for a sharper picture.
    cutoff, cliff = find_cutoff(_average(columns[::2]), rate)
    kbps = 0

    # A decoded excerpt says nothing about the length of the whole file
    if extension in LOSSY and 0 < seconds < MAX_SECONDS - 1:
        kbps = round((os.path.getsize(path) - _tag_size(path)) * 8 / seconds / 1000)
        # Pictures and such in the file make 320 look like 321
        kbps = next((usual for usual in (128, 160, 192, 224, 256, 320) if abs(kbps - usual) <= usual * 0.02), kbps)

    level, short, text = explain(extension, rate / 2, cutoff, cliff, kbps)

    return {
        "level": level, "short": short, "text": text, "cutoff": cutoff, "nyquist": rate / 2,
        # A line across a recording that merely fades would look like an accusation
        "png": _picture(columns, cutoff if cliff >= CLIFF_DB else None, rate / 2)
    }


def is_current(picture):
    """Whether a saved picture is as sharp as they are drawn now. They used to be half as high."""

    try:
        with open(picture, "rb") as handle:
            return handle.read(24)[16:] == struct.pack(">II", WIDTH, HEIGHT)
    except OSError:
        return False


# Reading #


def _find_ffmpeg():
    # Apps opened from the macOS Finder do not see Homebrew's folders
    return shutil.which("ffmpeg") or next(
        (path for path in ("/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg", "/opt/local/bin/ffmpeg")
         if os.path.isfile(path)), None)


def _decode(path, target):

    commands = []
    ffmpeg = _find_ffmpeg()

    # "file:" and an absolute path: names chosen by strangers must never be read as options or addresses
    path = os.path.abspath(path)

    if ffmpeg:
        commands.append([ffmpeg, "-v", "error", "-nostdin", "-y", "-i", "file:" + path, "-map", "0:a:0",
                         "-t", str(MAX_SECONDS), "-ac", "2", "-c:a", "pcm_s16le", "-f", "wav", target])

    if sys.platform == "darwin":
        # Comes with macOS
        commands.append(["/usr/bin/afconvert", "-f", "WAVE", "-d", "LEI16", path, target])

    options = {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}

    for command in commands:
        try:
            result = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL, timeout=300, check=False, **options)
        except (OSError, subprocess.SubprocessError):
            continue

        if result.returncode == 0 and os.path.isfile(target):
            return

    if ffmpeg:
        raise SpectrumError("the file could not be read. It may be damaged or incomplete")

    raise SpectrumError("this file needs ffmpeg to be read. Install it from ffmpeg.org, then try again")


def _tag_size(path):
    """Size of the tags and cover art at the start of an MP3, which are not sound."""

    with open(path, "rb") as handle:
        header = handle.read(10)

    if len(header) < 10 or header[:3] != b"ID3":
        return 0

    return 10 + sum((byte & 0x7F) << shift for byte, shift in zip(header[6:10], (21, 14, 7, 0)))


# Measuring #

_TWIDDLES = [cmath.exp(-2j * math.pi * k / FFT_SIZE) for k in range(FFT_SIZE // 2)]
_TAPER = [0.5 - 0.5 * math.cos(2 * math.pi * i / (FFT_SIZE - 1)) for i in range(FFT_SIZE)]


_STEPS = {FFT_SIZE // step: _TWIDDLES[::step] for step in (2 ** power for power in range(FFT_SIZE.bit_length() - 2))}


def _fft(values):
    """Most of the time of a check goes here, so it stops at four values and leaves the loops to map."""

    size = len(values)

    if size == 4:
        first, second, third, fourth = values
        a, b, c, d = first + third, first - third, second + fourth, (second - fourth) * -1j
        return [a + c, b + d, a - c, b - d]

    even = _fft(values[::2])
    odd = list(map(operator.mul, _STEPS[size], _fft(values[1::2])))
    return [*map(operator.add, even, odd), *map(operator.sub, even, odd)]


def _spectra(audio):
    """How loud each frequency is, at moments spread across the file."""

    channels, frames, rate = audio.getnchannels(), audio.getnframes(), audio.getframerate()

    if audio.getsampwidth() != 2 or frames < FFT_SIZE * 2:
        raise SpectrumError("the file is too short to check")

    # Skip fades at the start and end
    edge = int(min(5 * rate, frames * 0.05))
    step = (frames - 2 * edge - FFT_SIZE) / (WINDOWS - 2)    # The last one lies half a step into the edge

    def window(index):
        audio.setpos(edge + int(index * step))
        samples = array.array("h", audio.readframes(FFT_SIZE))

        if sys.byteorder == "big":
            samples.byteswap()

        if channels == 1:
            return samples

        return [left + right for left, right in zip(samples[::channels], samples[1::channels])]

    columns = []

    for index in range(0, WINDOWS, 2):
        # Two moments for the price of one: put the second in the imaginary part, then separate them
        both = _fft([complex(a * t, b * t) for a, b, t in zip(window(index), window(index + 1), _TAPER)])
        mirror = [value.conjugate() for value in both[:FFT_SIZE // 2:-1]]
        half = both[1:FFT_SIZE // 2]

        columns.append([abs(a + b) ** 2 for a, b in zip(half, mirror)])
        columns.append([abs(a - b) ** 2 for a, b in zip(half, mirror)])

        # This runs beside the interface in the same process. Let it breathe.
        time.sleep(0.001)

    if max(map(max, columns)) <= 0:
        raise SpectrumError("the file is silent")

    return columns


def _average(columns):
    totals = [sum(values) for values in zip(*columns)]
    peak = max(totals)
    return [10 * math.log10(max(total / peak, 1e-16)) for total in totals]


def _median(values):
    return sorted(values)[len(values) // 2]


def find_cutoff(levels, rate):
    """Where the sound stops, and whether it stops at a cliff: (frequency or None, cliff in dB).

    Only looks above 10 kHz: below that it is just music.
    """

    hz = rate / FFT_SIZE
    start = int(10000 / hz)

    if len(levels) - start < 200:
        return None, 0

    # An encoder removes everything above a line, so the level collapses within a few hundred Hz.
    # Compare the 300 Hz below each 500 Hz gap with the 300 Hz above it. Measuring the fall from the
    # overall level instead misses music that already slopes down before the line.
    gap, side = round(500 / hz), round(300 / hz)
    cliff, edge = max(
        (_median(levels[i - side:i]) - _median(levels[i + gap:i + gap + side]), i + gap // 2)
        for i in range(start + side, len(levels) - gap - side)
    )

    if cliff >= CLIFF_DB:
        return edge * hz, cliff

    # No cliff. Find where a gradual fade is halfway down, if there is one.
    band = levels[start:]
    reference = _median(band[:int(len(band) * 0.6)])
    floor = _median(band[int(len(band) * 0.92):])
    half = (reference + floor) / 2

    if reference - floor < 12:
        return None, cliff

    last = max(i for i in range(3, len(band)) if i == 3 or _median(band[i - 3:i + 4]) > half)
    cutoff = (start + last) * hz

    return (None if cutoff >= rate / 2 * 0.97 else cutoff), cliff


# Explaining #

# What an MP3 of at least this many kbps normally reaches, in Hz
MP3_REACH = ((310, 19000), (240, 18000), (180, 16400), (120, 15000))


def explain(extension, nyquist, cutoff, cliff, kbps):
    """(level, a few words for the list, sentences for the window)"""

    # The same ending is used for AAC and Apple Lossless
    lossless = extension in LOSSLESS or (extension == ".m4a" and kbps > 500)
    top = f"{(cutoff or nyquist) / 1000:.1f}".replace(".0", "") + " kHz"
    sharp = cutoff is not None and cliff >= CLIFF_DB

    if lossless:
        if sharp and cutoff < CD_LIMIT:
            return SUSPECT, f"stops at {top}", (
                f"The sound stops sharply at {top}. That is how an MP3 or similar file looks after being "
                "converted to lossless. Compare it with another copy if you can.")

        if sharp and nyquist > 25000 and cutoff < 26000:
            return UNSURE, f"stops at {top}", (
                f"The sound stops at {top}, although this file has room for up to {nyquist / 1000:.0f} kHz. "
                "It is probably CD quality saved as hi-res: good audio in a bigger file than it needs.")

        if cutoff is None or cutoff >= 19000:
            return GOOD, "full range" if cutoff is None else f"reaches {top}", (
                f"The sound reaches {top} without being cut off. This is what real lossless audio looks like.")

        return UNSURE, f"fades by {top}", (
            f"The sound fades out gradually and little is left above {top}. That is common in older, quieter "
            "and darker recordings, and is not a sign of a converted file.")

    if extension == ".mp3" and kbps:
        expected = next((reach for least, reach in MP3_REACH if kbps >= least), 0)

        if cutoff is None or cutoff >= expected:
            return GOOD, f"fits {kbps} kbps", f"The sound reaches {top}, which fits an MP3 of about {kbps} kbps."

        if sharp:
            return SUSPECT, f"stops at {top}", (
                f"The sound stops sharply at {top}, but an MP3 of about {kbps} kbps normally reaches "
                f"{expected / 1000:.0f} kHz or more. It may have been converted up from a smaller file.")

        return UNSURE, f"fades by {top}", (
            f"The sound fades out gradually and little is left above {top}. The recording itself is probably "
            f"like that. Nothing suggests this MP3 of about {kbps} kbps was converted up.")

    return UNSURE, f"reaches {top}", (
        f"The sound reaches {top}. There is no fixed limit to compare this type of file with, "
        "so listen to it or look at the picture.")


# Drawing #


def _picture(columns, cutoff, nyquist):
    """Time runs from left to right, pitch from bottom to top, louder is brighter."""

    per_row = len(columns[0]) / HEIGHT
    edges = [int(row * per_row) for row in range(HEIGHT + 1)]
    peak = max(map(max, columns))
    repeat = WIDTH // len(columns)
    pixels = []

    for column in columns:
        loudest = [max(column[low:high]) / peak for low, high in zip(edges, edges[1:])]
        pixels.append([
            max(0, min(254, int(254 * (1 + 10 * math.log10(max(value, 1e-12)) / RANGE_DB)))) for value in loudest
        ])

    rows = []
    cutoff_row = -1 if cutoff is None else int(cutoff / nyquist * HEIGHT)

    for row in reversed(range(HEIGHT)):
        line = bytearray()

        for index, column in enumerate(pixels):
            # Dashed line where the sound stops
            dash = row // 2 == cutoff_row // 2 and index // 8 % 2
            line += bytes([255 if dash else column[row]]) * repeat

        rows.append(b"\0" + bytes(line))

    stops = ((0, (0, 0, 0)), (60, (32, 12, 84)), (120, (140, 28, 110)), (180, (238, 90, 48)), (254, (255, 244, 170)))
    palette = bytearray()

    for (low, start), (high, end) in zip(stops, stops[1:]):
        for level in range(low, high):
            palette += bytes(round(a + (b - a) * (level - low) / (high - low)) for a, b in zip(start, end))

    palette += bytes(stops[-1][1]) + b"\xff\xff\xff"

    def chunk(name, data):
        return struct.pack(">I", len(data)) + name + data + struct.pack(">I", zlib.crc32(name + data))

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", WIDTH, HEIGHT, 8, 3, 0, 0, 0))
            + chunk(b"PLTE", bytes(palette)) + chunk(b"IDAT", zlib.compress(b"".join(rows), 6)) + chunk(b"IEND", b""))
