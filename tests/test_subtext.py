import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import subtext  # noqa: E402
from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QColor, QFont, QGuiApplication, QImage, QPainter  # noqa: E402

APP = QGuiApplication.instance() or QGuiApplication([])
TOOLS = all(shutil.which(name) for name in ("ffmpeg", "ffprobe", "tesseract"))


def segment(kind, pts, body):
    return b"PG" + struct.pack(">II", int(pts * 90000), 0) + bytes((kind,)) + struct.pack(">H", len(body)) + body


def encode_rle(pixels, width, height):
    out = bytearray()
    for row in range(height):
        line = pixels[row * width:(row + 1) * width]
        column = 0
        while column < width:
            colour, run = line[column], 1
            while column + run < width and line[column + run] == colour and run < 16383:
                run += 1
            if colour and run < 3:
                out.extend(bytes((colour,)) * run)
            else:
                flags = (0x80 if colour else 0) | (0x40 if run >= 64 else 0)
                out.append(0)
                out.extend(bytes((flags | (run >> 8), run & 255)) if run >= 64 else bytes((flags | run,)))
                if colour:
                    out.append(colour)
            column += run
        out.extend(b"\0\0")
    return bytes(out)


def text_pixels(text, width=760, height=110):
    """White text on nothing, as palette index 1 on 0."""
    image = QImage(width, height, QImage.Format.Format_Grayscale8)
    image.fill(0)
    painter = QPainter(image)
    font = QFont("Sans")
    font.setPixelSize(40)
    painter.setFont(font)
    painter.setPen(QColor(255, 255, 255))
    painter.drawText(image.rect(), Qt.AlignmentFlag.AlignCenter, text)
    painter.end()
    pixels = bytearray(width * height)
    for y in range(height):
        row = bytes(image.constScanLine(y))[:width]
        for x, value in enumerate(row):
            if value > 128:
                pixels[y * width + x] = 1
    return bytes(pixels), width, height


def make_sup(cues):
    """A PGS stream showing each (start, end, text) in turn on a 1920×1080 picture."""
    out = bytearray()
    palette = bytes((0, 0, 0, 16, 128, 128, 0, 1, 235, 128, 128, 255))
    for number, (start, end, text) in enumerate(cues):
        pixels, width, height = text_pixels(text)
        rle = encode_rle(pixels, width, height)
        x, y = (1920 - width) // 2, 900
        pcs = struct.pack(">HHBHBBBB", 1920, 1080, 0x10, number * 2, 0x80, 0, 0, 1) + struct.pack(">HBBHH", 0, 0, 0, x, y)
        wds = bytes((1, 0)) + struct.pack(">HHHH", x, y, width, height)
        ods = struct.pack(">HBB", 0, 0, 0xC0) + (len(rle) + 4).to_bytes(3, "big") + struct.pack(">HH", width, height) + rle
        out += segment(0x16, start, pcs) + segment(0x17, start, wds) + segment(0x14, start, palette) \
            + segment(0x15, start, ods) + segment(0x80, start, b"")
        clear = struct.pack(">HHBHBBBB", 1920, 1080, 0x10, number * 2 + 1, 0, 0, 0, 0)
        out += segment(0x16, end, clear) + segment(0x17, end, wds) + segment(0x80, end, b"")
    return bytes(out)


CUES = [(1.0, 3.5, "Where are you going?"), (4.0, 6.0, "To the harbor, before dark.")]


class Host:
    def __init__(self):
        self.memory = {}
        self.cancelled = threading.Event()
        self.reports = []

    def report(self, status, fraction=None, speed=""):
        self.reports.append((status, fraction))


class MediaFloHost(Host):
    """Like MediaFlo 1.14.8's host: subtitles with [sounds] are CC, and its default language is French."""

    def subtitle_settings(self):
        return {"defaultLanguage": "fr", "renameStandard": True, "renameCaptions": True}

    def subtitle_kind(self, path="", name=""):
        words = name.lower().split()
        text = Path(path).read_text(encoding="utf-8") if path else ""
        guessed = not words and "[" in text
        return {"captions": "sdh" in words or guessed, "forced": "forced" in words, "guessed": guessed}

    def subtitle_suffix(self, language, captions=False, forced=False):
        return f".{language}{'.cc' if captions else ''}{'.forced' if forced else ''}.srt"


class DataHost(Host):
    """Like MediaFlo's host, whose data_folder is a property, not a method."""

    def __init__(self, folder):
        super().__init__()
        self._folder = folder

    @property
    def data_folder(self):
        return self._folder


def bar_picture(width=200, height=60, bar=(80, 27, 40, 6), palette=None):
    """An indexed subtitle picture, transparent but for one bar of white letters."""
    pixels = bytearray(width * height)
    left, top, wide, tall = bar
    for row in range(top, top + tall):
        pixels[row * width + left:row * width + left + wide] = b"\x01" * wide
    return (0, 0, width, height, ("dvd", bytes(pixels)), palette or {0: (0, 0, 0, 0), 1: (255, 255, 255, 255)})


class SubtextTests(unittest.TestCase):
    def test_picture_cleanup_crops_and_enlarges_small_text_unless_turned_off(self):
        off = {"upscale": False, "crop": False, "contrast": False, "invert": False}
        plain = subtext.ink_picture(bar_picture(), 1, off)
        self.assertEqual((plain.width(), plain.height()), (232, 92))
        cleaned = subtext.ink_picture(bar_picture(), 1)
        self.assertLess(cleaned.width(), plain.width())
        self.assertGreater(cleaned.height() - 32, 6 + 4)
        self.assertIsNone(subtext.ink_picture(bar_picture(bar=(0, 0, 0, 0)), 1))

    def test_dark_letters_on_a_light_box_are_turned_around(self):
        palette = {0: (255, 255, 255, 255), 1: (0, 0, 0, 255)}
        pixels = bar_picture(palette=palette)[4][1]
        levels, inverted = subtext.ink_levels(pixels, palette, True, True)
        self.assertTrue(inverted)
        self.assertGreater(levels[1], levels[0])
        self.assertFalse(subtext.ink_levels(pixels, palette, True, False)[1])

    def test_forgetting_pictures_removes_only_kept_folders(self):
        with tempfile.TemporaryDirectory() as folder:
            host = DataHost(folder)
            root = subtext.pictures_root(host)
            self.assertEqual(root, Path(folder) / "pictures")
            kept = [root / name for name in ("a", "b", "c")]
            for place in kept:
                place.mkdir(parents=True)
                (place / "pictures.json").write_text("{}")
            outside = Path(folder) / "elsewhere"
            outside.mkdir()
            (outside / "pictures.json").write_text("{}")
            asked = [str(kept[0] / "pictures.json"), str(outside / "pictures.json")]
            self.assertEqual(subtext.query("forget", {"pictures": asked}, host), "1")
            self.assertEqual((kept[0].exists(), outside.exists()), (False, True))
            os.utime(kept[1], (0, 0))
            self.assertEqual(subtext.query("forget", {"older": 3600}, host), "1")
            self.assertEqual([place.exists() for place in kept[1:]], [False, True])

    def test_naming_follows_mediaflo_or_the_settings(self):
        with tempfile.TemporaryDirectory() as folder:
            srt = Path(folder) / "track.srt"
            srt.write_text("1\n00:00:01,000 --> 00:00:02,000\n[door slams]\n", encoding="utf-8")

            def name(host, text=False, **options):
                naming = subtext.Naming(options, host)
                if text:
                    naming.check_text(srt)
                return naming.path("/v/Movie.mkv", "eng", None, "").name

            mediaflo = MediaFloHost()
            self.assertEqual(name(mediaflo, title="English SDH"), "Movie.en.cc.srt")
            self.assertEqual(name(mediaflo, text=True), "Movie.en.cc.srt")
            self.assertEqual(name(mediaflo, text=True, captionsTag="on"), "Movie.en.srt")
            self.assertEqual(name(mediaflo, text=True, captionsTag="off", captions=True), "Movie.en.srt")
            self.assertEqual(name(mediaflo, title="Forced", forcedTag="off"), "Movie.en.srt")
            self.assertEqual(name(Host(), text=True, title="English SDH"), "Movie.en.srt")
            self.assertEqual(name(Host(), captions=True, forced=True), "Movie.en.cc.forced.srt")
        self.assertEqual((subtext.ocr_language("en"), subtext.ocr_language("fre"), subtext.ocr_language("xx")),
                         ("eng", "fra", ""))

    def test_pgs_pictures_decode_to_their_times_and_pixels(self):
        events = subtext.pgs_events(make_sup(CUES))
        self.assertEqual([(event["start"], event["end"]) for event in events], [(1.0, 3.5), (4.0, 6.0)])
        x, y, width, height, (kind, rle), palette = events[0]["images"][0]
        self.assertEqual((x, y, width, height), (580, 900, 760, 110))
        self.assertEqual(subtext.pgs_rle(rle, width, height), text_pixels(CUES[0][2])[0])
        self.assertEqual(palette[1][3], 255)

    def test_repeated_subtitles_join_and_empty_ones_drop(self):
        events = [{"start": 1, "end": 2}, {"start": 2, "end": 3}, {"start": 3, "end": 4}, {"start": 5, "end": None}]
        self.assertEqual(subtext.cues(events, ["Hi", "Hi", "", "Bye"]), [(1, 3, "Hi"), (5, 9, "Bye")])
        self.assertEqual(subtext.render([(61.5, 3723.004, "Hi\nthere")]), "1\n00:01:01,500 --> 01:02:03,004\nHi\nthere\n\n")

    def test_names_follow_the_video_and_language(self):
        self.assertEqual(subtext.subtitle_path("/v/Movie (2020).mkv", "eng", False).name, "Movie (2020).en.srt")
        self.assertEqual(subtext.subtitle_path("/v/Movie.mkv", "fre", True).name, "Movie.fr.forced.srt")
        self.assertEqual(subtext.subtitle_path("/v/Movie.mkv", "und", False).name, "Movie.srt")
        self.assertEqual(subtext.subtitle_path("/v/Movie.mkv", "eng", False, "/out"), Path("/out/Movie.en.srt"))
        self.assertEqual(subtext.subtitle_path("/v/Movie.mkv", "eng", True, captions=True).name, "Movie.en.cc.forced.srt")
        self.assertEqual(subtext.track_flags({"hearing_impaired": 1}, ""), (True, False))
        self.assertEqual(subtext.track_flags({}, "English (SDH)"), (True, False))
        self.assertEqual(subtext.track_flags({}, "Forced"), (False, True))
        self.assertEqual(subtext.track_flags({}, "Commentary"), (False, False))
        clip = "/v/Harbor Lights (2019)/BDMV/STREAM/00800.m2ts"
        self.assertEqual(subtext.subtitle_path(clip, "eng", False), Path("/v/Harbor Lights (2019)/Harbor Lights (2019) - 00800.en.srt"))
        self.assertEqual(subtext.subtitle_path(clip, "eng", False, "/out", "Harbor Lights (2019)"),
                         Path("/out/Harbor Lights (2019).en.srt"))
        with tempfile.TemporaryDirectory() as folder:
            disc = Path(folder) / "HARBOR_S1_D2"
            (disc / "BDMV" / "STREAM").mkdir(parents=True)
            (disc / "mediaflo-names.json").write_text('{"names": {"00801": "Harbor Lights: Pier - S01E05"}}')
            self.assertEqual(subtext.subtitle_path(disc / "BDMV/STREAM/00801.m2ts", "eng", False).name,
                             "Harbor Lights Pier - S01E05.en.srt")
            self.assertEqual(subtext.subtitle_path(disc / "BDMV/STREAM/00802.m2ts", "eng", False).name,
                             "HARBOR_S1_D2 - 00802.en.srt")
        self.assertEqual(subtext.tidy(" |  think so.\n\n| was there \f"), "I think so.\nI was there")

    def test_the_folder_query_makes_the_chosen_folder(self):
        with tempfile.TemporaryDirectory() as folder:
            chosen = Path(folder) / "Subtitles" / "Movies"
            self.assertEqual(subtext.query("folder", {"folder": str(chosen)}, Host()), str(chosen))
            self.assertTrue(chosen.is_dir())

    @unittest.skipUnless(TOOLS, "needs ffmpeg, ffprobe, and tesseract")
    def test_blu_ray_and_dvd_tracks_are_read_into_srt_files(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "track.sup").write_bytes(make_sup(CUES))
            video = root / "Harbor.mkv"
            subprocess.run(["ffmpeg", "-v", "error", "-copyts", "-f", "lavfi", "-i", "color=black:s=320x180:d=7", "-i", str(root / "track.sup"),
                            "-map", "0", "-map", "1", "-map", "1", "-c:v", "libx264", "-c:s:0", "copy", "-c:s:1", "dvdsub",
                            "-metadata:s:s:0", "language=eng", "-metadata:s:s:1", "language=eng",
                            "-disposition:s:1", "forced", str(video)], check=True)
            host = Host()
            scanned = json.loads(subtext.action("scan", {"paths": [str(video)]}, host))
            tracks = scanned[0]["tracks"]
            self.assertEqual([(track["kind"], track["language"], track["forced"]) for track in tracks],
                             [("PGS", "eng", False), ("DVD", "eng", True)])
            # FFmpeg's DVD encoder drops the end times, so only the Blu-ray track keeps them.
            for track, name, timing in zip(tracks, ("Harbor.en.srt", "Harbor.en.forced.srt"),
                                           ("00:00:01,000 --> 00:00:03,500", "00:00:01,000 --> 00:00:04,000")):
                result = json.loads(subtext.action("read", {"path": str(video), **track, "folder": str(root / "out")}, host))
                self.assertEqual(Path(result["srt"]), root / "out" / name)
                text = Path(result["srt"]).read_text(encoding="utf-8")
                self.assertIn(timing, text)
                self.assertIn("Where are you going?", text)
                self.assertIn("harbor, before dark", text)
            self.assertEqual(host.reports[-1][1], 1.0)
            with self.assertRaisesRegex(RuntimeError, "already there"):
                subtext.action("read", {"path": str(video), **tracks[0], "folder": str(root / "out")}, host)
            beside = json.loads(subtext.action("read", {"path": str(video), **tracks[0], "saveTo": "beside"}, host))
            self.assertEqual(Path(beside["srt"]), root / "Harbor.en.srt")
            unknown = {**tracks[0], "language": "und", "fallbackLanguage": "mediaflo"}
            followed = json.loads(subtext.action("read", {"path": str(video), **unknown, "saveTo": "beside"}, MediaFloHost()))
            installed = subtext.tools({}, {}, None)["languages"]
            self.assertEqual((Path(followed["srt"]).name, followed["language"]),
                             ("Harbor.fr.srt", "fra" if "fra" in installed or not installed else "eng"))
            # Read by two Tesseracts at once, with the pictures kept for review in Subtext's data folder.
            data = DataHost(str(root / "data"))
            kept = json.loads(subtext.action("read", {"path": str(video), **tracks[0], "folder": str(root / "kept"),
                                                      "workers": 2}, data))
            self.assertIn("Where are you going?", Path(kept["srt"]).read_text(encoding="utf-8"))
            index = Path(kept["pictures"])
            self.assertEqual(index.parent.parent, root / "data" / "pictures")
            cues = json.loads(index.read_text(encoding="utf-8"))["cues"]
            self.assertEqual([cue["start"] for cue in cues], [1.0, 4.0])
            for cue in cues:
                self.assertTrue(all((index.parent / picture[kind]).is_file()
                                    for picture in cue["pictures"] for kind in ("source", "read")))
            unkept = json.loads(subtext.action("read", {"path": str(video), **tracks[0], "folder": str(root / "unkept"),
                                                        "keepPictures": False}, data))
            self.assertEqual(unkept["pictures"], "")
            self.assertEqual(subtext.query("forget", {"pictures": [str(index)]}, data), "1")
            self.assertFalse(index.parent.exists())
            host.cancelled.set()
            with self.assertRaisesRegex(RuntimeError, "Stopped"):
                subtext.action("read", {"path": str(video), **tracks[0], "overwrite": True}, host)


if __name__ == "__main__":
    unittest.main()
