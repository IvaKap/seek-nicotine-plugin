# SPDX-License-Identifier: GPL-3.0-or-later
import array
import math
import os
import random
import shutil
import sys
import tempfile
import unittest
import wave

from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "seek"))
import seek_spectrum as spectrum  # noqa: E402

HZ = 44100 / spectrum.FFT_SIZE


def levels(shape):
    return [shape(i * HZ) for i in range(1, spectrum.FFT_SIZE // 2)]


class Cutoff(unittest.TestCase):

    def judge(self, shape, extension=".flac", kbps=0):
        cutoff, cliff = spectrum.find_cutoff(levels(shape), 44100)
        return spectrum.explain(extension, 22050, cutoff, cliff, kbps)

    def test_lossless(self):
        self.assertEqual(self.judge(lambda f: -50)[:2], ("good", "full range"))
        self.assertEqual(self.judge(lambda f: -50 if f < 16000 else -110)[0], "suspect")
        # Music that already slopes down before the line. Seek the app missed these.
        self.assertEqual(self.judge(lambda f: -50 - f / 700 if f < 19500 else -115)[0], "suspect")
        # What CDs look like at the very top
        self.assertEqual(self.judge(lambda f: -50 if f < 21200 else -110)[0], "good")
        # An old, dark recording
        self.assertEqual(self.judge(lambda f: -50 - max(0, f - 10000) / 150)[0], "unsure")

    def test_mp3_is_judged_by_its_bitrate(self):
        shelf = lambda f: -50 if f < 16500 else -110  # noqa: E731
        self.assertEqual(self.judge(shelf, ".mp3", 128)[0], "good")
        self.assertEqual(self.judge(shelf, ".mp3", 320)[0], "suspect")
        self.assertEqual(self.judge(lambda f: -50 if f < 20200 else -110, ".mp3", 320)[0], "good")


class Files(unittest.TestCase):

    def setUp(self):
        self.folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.folder)

    def write(self, name, samples):
        path = os.path.join(self.folder, name)
        with wave.open(path, "wb") as audio:
            audio.setparams((1, 2, 44100, 0, "NONE", ""))
            audio.writeframes(array.array("h", samples).tobytes())
        return path

    def check(self, path):
        with patch.object(spectrum, "_decode", shutil.copy):
            return spectrum.check(path)

    def test_noise_is_full_range_and_has_a_picture(self):
        rng = random.Random(1)
        finding = self.check(self.write("noise.wav", [rng.randint(-9000, 9000) for _ in range(88200)]))
        self.assertEqual(finding["short"], "full range")
        self.assertTrue(finding["png"].startswith(b"\x89PNG"))

        picture = os.path.join(self.folder, "noise.png")
        self.assertFalse(spectrum.is_current(picture))
        with open(picture, "wb") as handle:
            handle.write(finding["png"])
        self.assertTrue(spectrum.is_current(picture))
        with patch.object(spectrum, "HEIGHT", 1440):
            self.assertFalse(spectrum.is_current(picture))

    def test_fft_finds_a_tone(self):
        path = self.write("tone.wav", [int(9000 * math.sin(2 * math.pi * 5000 * i / 44100)) for i in range(88200)])
        with wave.open(path) as audio:
            average = spectrum._average(spectrum._spectra(audio))
        self.assertAlmostEqual((average.index(max(average)) + 1) * HZ, 5000, delta=HZ)

    def test_files_that_cannot_be_checked(self):
        for name, samples in (("short.wav", [1] * 100), ("silent.wav", [0] * 88200)):
            with self.subTest(name), self.assertRaises(spectrum.SpectrumError):
                self.check(self.write(name, samples))

        with self.assertRaises(spectrum.SpectrumError):
            spectrum.check("cover.jpg")

        broken = os.path.join(self.folder, "broken.flac")
        with open(broken, "wb") as handle:
            handle.write(b"not audio")
        with self.assertRaises(spectrum.SpectrumError):
            spectrum.check(broken)


if __name__ == "__main__":
    unittest.main()
