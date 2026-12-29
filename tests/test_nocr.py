"""The nOCR engine: Subtitle Edit's seconv reads a track instead of Tesseract. The program and the database are found per
operating system, seconv and FFmpeg are run with the right command lines (mocked here, so no Subtitle Edit is needed),
progress is read from seconv's lines, Stop ends it, failures are reported, and the SRT it wrote is saved like any other.

The settings window tests need MediaFlo with plugin windows (found beside this checkout or at $MEDIAFLO)."""
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))

import subtext  # noqa: E402

SRT = """1
00:00:01,000 --> 00:00:03,500
Where are you going?

2
00:00:04,000 --> 00:00:06,000
To the harbor, before dark.
It will be raining soon.
"""


class Host:
    def __init__(self):
        self.memory = {}
        self.cancelled = threading.Event()
        self.reports = []

    def report(self, status, fraction=None, speed=""):
        self.reports.append((status, fraction))


class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)

    def test_seconv_is_looked_for_where_subtitle_edit_installs_it_on_each_system(self):
        windows = subtext.seconv_folders("win32", {"ProgramFiles": r"C:\Program Files", "LocalAppData": r"C:\Users\me\AppData\Local"}, self.home)
        self.assertEqual([Path(folder) for folder in windows],
                         [Path(r"C:\Program Files") / "Subtitle Edit", Path(r"C:\Users\me\AppData\Local") / "Programs" / "Subtitle Edit"])
        mac = subtext.seconv_folders("darwin", {}, self.home)
        self.assertEqual(mac[0], "/Applications/Subtitle Edit.app/Contents/MacOS")
        self.assertIn("/opt/homebrew/bin", mac)
        linux = subtext.seconv_folders("linux", {}, self.home)
        self.assertEqual(linux[0], str(self.home / ".local" / "bin"))
        self.assertIn("/opt/subtitleedit", linux)

    def test_seconv_found_on_path_in_an_install_folder_or_as_chosen(self):
        bin_folder = self.home / "bin"
        bin_folder.mkdir()
        installed = bin_folder / "seconv"
        installed.write_text("#!/bin/sh\n")
        chosen = self.home / "elsewhere-seconv"
        chosen.write_text("#!/bin/sh\n")
        with patch.object(subtext.shutil, "which", return_value=None), patch.object(subtext, "seconv_folders", return_value=[str(bin_folder)]):
            self.assertEqual(subtext.seconv_program(), str(installed))
            self.assertEqual(subtext.seconv_program(str(chosen)), str(chosen))
            self.assertEqual(subtext.seconv_program(str(self.home / "missing")), str(installed))
        with patch.object(subtext.shutil, "which", return_value="/usr/bin/seconv"):
            self.assertEqual(subtext.seconv_program(), "/usr/bin/seconv")
        with patch.object(subtext.shutil, "which", return_value=None), patch.object(subtext, "seconv_folders", return_value=[]):
            self.assertEqual(subtext.seconv_program(), "")

    def test_the_database_folders_follow_each_systems_data_folder(self):
        linux = subtext.nocr_folders("", "linux", {}, self.home)
        self.assertEqual(linux, [str(self.home / ".config" / "Subtitle Edit" / name) for name in ("Ocr", "OCR")])
        configured = subtext.nocr_folders("", "linux", {"XDG_CONFIG_HOME": str(self.home / "xdg")}, self.home)
        self.assertEqual(configured[0], str(self.home / "xdg" / "Subtitle Edit" / "Ocr"))
        mac = subtext.nocr_folders("", "darwin", {}, self.home)
        self.assertEqual(mac[0], str(self.home / "Library" / "Application Support" / "Subtitle Edit" / "Ocr"))
        self.assertIn(str(self.home / ".config" / "Subtitle Edit" / "OCR"), mac)
        windows = subtext.nocr_folders("", "win32", {"AppData": str(self.home / "Roaming")}, self.home)
        self.assertEqual(windows[0], str(self.home / "Roaming" / "Subtitle Edit" / "Ocr"))
        beside = subtext.nocr_folders(str(self.home / "se" / "seconv"), "linux", {}, self.home)
        self.assertIn(str(self.home / "se" / "Ocr"), beside)

    def test_latin_nocr_is_found_in_either_spelling_of_the_folder_unless_another_is_chosen(self):
        self.assertEqual(subtext.nocr_database("", "", "linux", {}, self.home), "")
        folder = self.home / ".config" / "Subtitle Edit" / "OCR"
        folder.mkdir(parents=True)
        (folder / "Latin.nocr").write_bytes(b"x")
        self.assertEqual(subtext.nocr_database("", "", "linux", {}, self.home), str(folder / "Latin.nocr"))
        other = self.home / "Greek.nocr"
        other.write_bytes(b"x")
        self.assertEqual(subtext.nocr_database(str(other), "", "linux", {}, self.home), str(other))
        # A chosen file that isn't there is not quietly swapped for the default.
        self.assertEqual(subtext.nocr_database(str(self.home / "gone.nocr"), "", "linux", {}, self.home), "")

    def test_tools_report_seconv_its_version_and_the_database(self):
        database = self.home / "Latin.nocr"
        database.write_bytes(b"x")
        with patch.object(subtext, "seconv_program", return_value="/opt/subtitleedit/seconv"), \
                patch.object(subtext, "seconv_version", return_value="5.5.0") as version:
            memory = {}
            found = subtext.tools({"nocrDatabase": str(database)}, memory)
            self.assertEqual((found["seconv"], found["seconvVersion"], found["nocrDatabase"]),
                             ("/opt/subtitleedit/seconv", "5.5.0", str(database)))
            subtext.tools({}, memory)
            self.assertEqual(version.call_count, 1)

    def test_the_version_comes_from_help_json_when_version_prints_nothing(self):
        answers = iter([subprocess.CompletedProcess([], 0, "", ""), subprocess.CompletedProcess([], 0, '{"name": "seconv", "version": "5.5.0"}', "")])
        with patch.object(subtext.subprocess, "run", side_effect=lambda command, **_: next(answers)):
            self.assertEqual(subtext.seconv_version("seconv"), "5.5.0")
        with patch.object(subtext.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, "seconv 5.6.1\n", "")):
            self.assertEqual(subtext.seconv_version("seconv"), "5.6.1")


class ReadingTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.video = self.root / "Harbor.mkv"
        self.video.write_bytes(b"video")
        self.database = self.root / "Latin.nocr"
        self.database.write_bytes(b"x")
        self.commands = []
        self.options = {"path": str(self.video), "index": 3, "kind": "PGS", "language": "eng", "ocrEngine": "nocr",
                        "seconv": "/se/seconv", "nocrDatabase": str(self.database), "folder": str(self.root / "out")}
        self.tools = {"ffmpeg": "/usr/bin/ffmpeg", "ffprobe": "/usr/bin/ffprobe", "tesseract": "", "languages": [], "version": "",
                      "seconv": "/se/seconv", "seconvVersion": "5.5.0", "nocrDatabase": str(self.database), "defaultFolder": ""}
        patcher = patch.object(subtext, "tools", side_effect=lambda options, memory, host=None: dict(self.tools))
        patcher.start()
        self.addCleanup(patcher.stop)

    def fake_run(self, srt=SRT, name="track.srt", lines=("  OCR 1/2 (50%)...", "  OCR 2/2 (100%)..."), fail=None):
        """A run_cancellable that makes what FFmpeg and seconv would."""
        def run(command, cancelled, environment=None, on_line=None):
            self.commands.append(list(command))
            if command[0].endswith("ffmpeg"):
                Path(command[-1]).write_bytes(b"picture subtitles")
                return ""
            if fail:
                raise RuntimeError("seconv failed: 1")
            for line in lines:
                on_line(line)
            out = next(argument.split(":", 1)[1] for argument in command if argument.startswith("--output-folder:"))
            if srt is not None:
                (Path(out) / name).write_text(srt, encoding="utf-8")
            return ""
        return patch.object(subtext, "run_cancellable", side_effect=run)

    def test_a_blu_ray_track_is_taken_out_as_sup_and_read_by_seconv(self):
        host = Host()
        with self.fake_run():
            result = subtext.read_track(self.options, host)
        ffmpeg, seconv = self.commands
        self.assertEqual(ffmpeg[:2], ["/usr/bin/ffmpeg", "-nostdin"])
        self.assertEqual(ffmpeg[ffmpeg.index("-map") + 1], "0:3")
        self.assertEqual(ffmpeg[ffmpeg.index("-c") + 1], "copy")
        self.assertEqual(ffmpeg[ffmpeg.index("-f") + 1], "sup")
        self.assertTrue(ffmpeg[-1].endswith("track.sup"))
        self.assertEqual(seconv[:3], ["/se/seconv", ffmpeg[-1], "subrip"])
        self.assertIn("--ocr-engine:nocr", seconv)
        self.assertIn(f"--ocr-db:{self.database}", seconv)
        self.assertTrue(any(argument.startswith("--output-folder:") for argument in seconv))
        self.assertIn("--overwrite", seconv)
        self.assertEqual(Path(result["srt"]), self.root / "out" / "Harbor.en.srt")
        self.assertEqual((result["cues"], result["pictures"]), (2, ""))
        text = Path(result["srt"]).read_text(encoding="utf-8")
        self.assertIn("00:00:01,000 --> 00:00:03,500\nWhere are you going?", text)
        self.assertIn("To the harbor, before dark.\nIt will be raining soon.", text)

    def test_a_dvd_track_is_taken_out_as_a_one_track_matroska_file(self):
        with self.fake_run(name="track.eng.srt"):
            result = subtext.read_track({**self.options, "kind": "DVD", "index": 4}, Host())
        ffmpeg, seconv = self.commands
        self.assertEqual(ffmpeg[ffmpeg.index("-map") + 1], "0:4")
        self.assertEqual(ffmpeg[ffmpeg.index("-f") + 1], "matroska")
        self.assertTrue(ffmpeg[-1].endswith("track.mkv"))
        self.assertEqual(seconv[1], ffmpeg[-1])
        # No --track-number: the file holds only the track.
        self.assertFalse(any(argument.startswith("--track-number") for argument in seconv))
        self.assertTrue(Path(result["srt"]).is_file())

    def test_disc_clips_are_named_like_tesseracts_results(self):
        clip = self.root / "My Disc" / "BDMV" / "STREAM" / "00800.m2ts"
        clip.parent.mkdir(parents=True)
        clip.write_bytes(b"video")
        with self.fake_run():
            result = subtext.read_track({**self.options, "path": str(clip), "saveTo": "folder"}, Host())
        self.assertEqual(Path(result["srt"]).name, "My Disc - 00800.en.srt")
        self.assertEqual(self.commands[0][self.commands[0].index("-i") + 1], str(clip))

    def test_forced_and_caption_tracks_and_replacing_follow_the_normal_rules(self):
        with self.fake_run():
            forced = subtext.read_track({**self.options, "forced": True, "forcedTag": "on"}, Host())
        self.assertEqual(Path(forced["srt"]).name, "Harbor.en.forced.srt")
        with self.fake_run(), self.assertRaisesRegex(RuntimeError, "already there"):
            subtext.read_track({**self.options, "forced": True, "forcedTag": "on"}, Host())
        self.assertEqual(len(self.commands), 2, "a file already there is found before anything is extracted")
        with self.fake_run():
            again = subtext.read_track({**self.options, "forced": True, "forcedTag": "on", "overwrite": True}, Host())
        self.assertEqual(again["srt"], forced["srt"])
        with self.fake_run():
            beside = subtext.read_track({**self.options, "saveTo": "beside"}, Host())
        self.assertEqual(Path(beside["srt"]), self.root / "Harbor.en.srt")

    def test_progress_lines_become_the_reading_progress(self):
        host = Host()
        with self.fake_run(lines=("\u2026", "  OCR 1/4 (25%)...", "  OCR 2/4 (50%)...", "  OCR 4/4 (100%)...")):
            subtext.read_track(self.options, host)
        fractions = [fraction for _status, fraction in host.reports]
        self.assertEqual(fractions, [0, 0.1, 0.1 + 0.9 * 0.25, 0.1 + 0.9 * 0.5, 1.0])
        self.assertTrue(all(first <= second for first, second in zip(fractions, fractions[1:])))

    def test_missing_seconv_or_database_are_said_plainly(self):
        self.tools["seconv"] = ""
        with self.assertRaisesRegex(RuntimeError, "seconv was not found"):
            subtext.read_track(self.options, Host())
        self.tools.update(seconv="/se/seconv", nocrDatabase="")
        with self.assertRaisesRegex(RuntimeError, "No nOCR database .* was found"):
            subtext.read_track({**self.options, "nocrDatabase": ""}, Host())
        with self.assertRaisesRegex(RuntimeError, "gone.nocr was not found"):
            subtext.read_track({**self.options, "nocrDatabase": "gone.nocr"}, Host())
        self.assertEqual(self.commands, [])

    def test_a_seconv_failure_shows_the_reason_from_its_json_report(self):
        report = {"success": False, "files": [{"error": "nOCR database not found: x"}], "errors": ["track.sup: nOCR database not found: x"]}
        asked = []

        def run(command, **_):
            asked.append(command)
            return subprocess.CompletedProcess(command, 1, json.dumps(report), "")

        with self.fake_run(fail=True), patch.object(subtext.subprocess, "run", side_effect=run):
            with self.assertRaisesRegex(RuntimeError, r"seconv failed: track.sup: nOCR database not found: x"):
                subtext.read_track(self.options, Host())
        self.assertEqual(asked[0][-1], "--json")
        self.assertIn("--ocr-engine:nocr", asked[0])
        # When even the report is no help, the exit code is what is left.
        with self.fake_run(fail=True), patch.object(subtext.subprocess, "run", side_effect=OSError("gone")):
            with self.assertRaisesRegex(RuntimeError, "seconv failed: 1"):
                subtext.read_track(self.options, Host())

    def test_no_text_is_reported_and_nothing_is_written(self):
        for srt in (None, "", "1\n00:00:01,000 --> 00:00:02,000\n\n"):
            with self.fake_run(srt=srt), self.assertRaisesRegex(RuntimeError, "No text could be read"):
                subtext.read_track(self.options, Host())
        self.assertFalse((self.root / "out").exists() and any((self.root / "out").iterdir()))

    def test_stop_ends_the_reading(self):
        host = Host()
        host.cancelled.set()

        def run(command, cancelled, environment=None, on_line=None):
            if cancelled.is_set():
                raise subtext.Cancelled()
            return ""

        with patch.object(subtext, "run_cancellable", side_effect=run), self.assertRaisesRegex(RuntimeError, "Stopped"):
            subtext.action("read", self.options, host)

    def test_tesseract_stays_the_default_and_never_starts_seconv(self):
        self.tools.update(tesseract="/usr/bin/tesseract", languages=["eng"])
        options = {key: value for key, value in self.options.items() if key != "ocrEngine"}
        with patch.object(subtext, "read_nocr", side_effect=AssertionError("nOCR is off")), \
                patch.object(subtext, "pgs_events", return_value=[]), \
                patch.object(subtext, "run_cancellable", return_value=""):
            Path(self.root / "x").write_bytes(b"")
            with patch.object(subtext.Path, "read_bytes", return_value=b""), self.assertRaisesRegex(RuntimeError, "no subtitles to read"):
                subtext.read_track(options, Host())
        self.tools["tesseract"] = ""
        with self.assertRaisesRegex(RuntimeError, "Tesseract was not found"):
            subtext.read_track(options, Host())


class ProcessTests(unittest.TestCase):
    def script(self, body):
        return [sys.executable, "-u", "-c", body]

    def test_lines_arrive_as_the_program_prints_them_and_a_failure_is_raised(self):
        seen = []
        subtext.run_cancellable(self.script("print('  OCR 1/2 (50%)...'); print('  OCR 2/2 (100%)...')"), threading.Event(), on_line=seen.append)
        self.assertEqual(seen, ["  OCR 1/2 (50%)...", "  OCR 2/2 (100%)..."])
        with self.assertRaisesRegex(RuntimeError, "failed: it broke"):
            subtext.run_cancellable(self.script("import sys; print('x'); sys.stderr.write('it broke\\n'); sys.exit(1)"),
                                    threading.Event(), on_line=seen.append)

    def test_stop_kills_a_running_program(self):
        cancelled = threading.Event()
        started = time.monotonic()
        threading.Timer(0.5, cancelled.set).start()
        with self.assertRaises(subtext.Cancelled):
            subtext.run_cancellable(self.script("import time; print('  OCR 1/9 (11%)...'); time.sleep(60)"), cancelled, on_line=lambda line: None)
        self.assertLess(time.monotonic() - started, 10)


class SrtTests(unittest.TestCase):
    def test_seconvs_srt_is_read_back_into_cues(self):
        self.assertEqual(subtext.parse_srt("\ufeff" + SRT.replace("\n", "\r\n")),
                         [(1.0, 3.5, "Where are you going?"), (4.0, 6.0, "To the harbor, before dark.\nIt will be raining soon.")])
        self.assertEqual(subtext.parse_srt("1\n00:00:01,000 --> 00:00:02,000\n<i>Hi</i>\n\n2\n00:00:02,010 --> 00:00:03,000\n<i>Hi</i>\n"),
                         [(1.0, 3.0, "<i>Hi</i>")])
        self.assertEqual(subtext.parse_srt(""), [])


SECONV, NOCR_DB = os.environ.get("SECONV", ""), os.environ.get("NOCR_DB", "")


@unittest.skipUnless(SECONV and NOCR_DB and subtext.shutil.which("ffmpeg") and subtext.shutil.which("ffprobe"),
                     "Set SECONV and NOCR_DB (and have FFmpeg) to run with the real Subtitle Edit")
class RealSeconvTests(unittest.TestCase):
    """End to end with Subtitle Edit's own seconv: it draws the cues as a PGS stream, FFmpeg puts that in a Matroska
    file, and, for DVD, turns it into a DVD subtitle track; Subtext reads both back through its normal worker."""

    def test_pgs_and_dvd_tracks_are_read_back_with_the_right_text_and_times(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "subs.srt").write_text(SRT + "\n3\n00:00:07,000 --> 00:00:09,000\n\"I don't know,\" she said.\n", encoding="utf-8")
            subprocess.run([SECONV, str(root / "subs.srt"), "bluraysup", "--resolution:1920x1080", "--overwrite"], check=True, capture_output=True)
            video = root / "Harbor.mkv"
            subprocess.run(["ffmpeg", "-v", "error", "-copyts", "-f", "lavfi", "-i", "color=black:s=320x180:d=10", "-i", str(root / "subs.sup"),
                            "-map", "0", "-map", "1", "-map", "1", "-c:v", "libx264", "-c:s:0", "copy", "-c:s:1", "dvdsub",
                            "-metadata:s:s:0", "language=eng", "-metadata:s:s:1", "language=eng", str(video)], check=True)
            host = Host()
            options = {"ocrEngine": "nocr", "seconv": SECONV, "nocrDatabase": NOCR_DB, "folder": str(root / "out")}
            tracks = json.loads(subtext.action("scan", {"paths": [str(video)]}, host))[0]["tracks"]
            self.assertEqual([track["kind"] for track in tracks], ["PGS", "DVD"])
            for track in tracks:
                result = json.loads(subtext.action("read", {"path": str(video), **track, **options,
                                                            "folder": str(root / track["kind"])}, host))
                self.assertEqual(Path(result["srt"]), root / track["kind"] / "Harbor.en.srt")
                text = Path(result["srt"]).read_text(encoding="utf-8")
                self.assertEqual([cue[2] for cue in subtext.parse_srt(text)],
                                 ["Where are you going?", "To the harbor, before dark.\nIt will be raining soon.", "\"I don't know,\" she said."])
                self.assertEqual([round(cue[0]) for cue in subtext.parse_srt(text)], [1, 4, 7])
            self.assertIn(1.0, [fraction for _status, fraction in host.reports])
            # A database that isn't a database comes back in seconv's own words.
            bad = root / "Bad.nocr"
            bad.write_bytes(b"not a database")
            with self.assertRaisesRegex(RuntimeError, "seconv failed: .+"):
                subtext.action("read", {"path": str(video), **tracks[0], **options, "nocrDatabase": str(bad), "overwrite": True}, host)


try:
    from PySide6.QtCore import QSettings
    from PySide6.QtQml import QQmlEngine, QQmlExpression
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
    sys.path.insert(0, os.environ.get("MEDIAFLO", str(HERE.parent / "MediaFlo")))
    from mediaflo.plugins import load_plugin
    from mediaflo.transcode import TranscoderDialog
    WINDOW = True
except ImportError:
    WINDOW = False


def walk(item):
    yield item
    for child in item.childItems():
        yield from walk(child)


@unittest.skipUnless(WINDOW, "MediaFlo is not available")
class SettingsTests(unittest.TestCase):
    def setUp(self):
        QApplication.instance() or QApplication([])
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        state_root = patch("mediaflo.appsettings.state_root", return_value=self.root / "state")
        state_root.start()
        self.addCleanup(state_root.stop)
        settings = QSettings(str(self.root / "settings.ini"), QSettings.Format.IniFormat)
        self.dialog = TranscoderDialog(load_plugin(HERE), settings)
        self.addCleanup(self.dialog.close_for_shutdown)
        self.dialog.resize(900, 900)
        self.dialog.show()
        QTest.qWait(80)
        self.top = self.dialog.view.rootObject()
        self.qml = next((item for item in walk(self.top) if item.property("job") is not None), self.top)
        if not self.evaluate("root.supported"):
            self.skipTest("Subtext isn't supported here.")
        self.evaluate("root.showSettings = true")
        QTest.qWait(50)

    def evaluate(self, expression):
        value = QQmlExpression(QQmlEngine.contextForObject(self.qml), self.qml, expression).evaluate()[0]
        return value.toVariant() if hasattr(value, "toVariant") else value

    def shown(self, name):
        item = next((item for item in walk(self.top) if item.objectName() == name), None)
        return item is not None and bool(item.isVisible())

    def test_tesseract_is_the_default_and_shows_its_own_settings_only(self):
        self.assertEqual(self.evaluate("root.ocrEngine"), "tesseract")
        self.assertTrue(self.shown("tesseractPath"))
        self.assertTrue(self.shown("fallbackLanguage"))
        self.assertFalse(self.shown("seconvPath"))
        self.assertFalse(self.shown("nocrDatabasePath"))

    def test_the_install_button_shows_while_nocr_is_missing_and_the_summary_once_it_is_there(self):
        self.evaluate("root.saveSetting('ocrEngine', 'nocr')")
        base = "ffmpeg: '', ffprobe: '', tesseract: '', languages: [], seconvAsset: 'SeConv-Linux-x64.tar.gz'"
        self.evaluate("root.toolInfo = ({ %s, seconv: '', seconvVersion: '', nocrDatabase: '', downloads: { seconv: '/d/SeConv-Linux-x64.tar.gz', databases: ['/d/Latin.nocr'] } })" % base)
        QTest.qWait(60)
        self.assertTrue(self.shown("nocrInstallButton"))
        self.assertTrue(self.shown("nocrFilesButton"))
        self.assertTrue(self.shown("nocrDownloadsButton"))
        self.assertFalse(self.shown("nocrReady"))
        button = next(item for item in walk(self.top) if item.objectName() == "nocrDownloadsButton")
        self.assertEqual(button.property("text"), "Install SeConv-Linux-x64.tar.gz and Latin.nocr from Downloads")
        self.assertIn("SeConv-Linux-x64.tar.gz", next(item for item in walk(self.top) if item.objectName() == "nocrManual").property("text"))
        self.evaluate("root.toolInfo = ({ %s, seconv: '/s/seconv', seconvVersion: '5.6.0', nocrDatabase: '/s/Latin.nocr', installed: { seconv: '/s/seconv', databases: ['Latin.nocr'] } })" % base)
        QTest.qWait(60)
        self.assertFalse(self.shown("nocrInstallButton"))
        self.assertFalse(self.shown("nocrDownloadsButton"))
        self.assertTrue(self.shown("nocrReady"))
        self.assertTrue(self.shown("nocrReinstallButton"))
        self.assertTrue(self.shown("nocrCheckButton"))

    def test_the_engine_choice_is_kept_and_swaps_the_settings_shown(self):
        self.evaluate("root.saveSetting('ocrEngine', 'nocr')")
        self.evaluate("root.saveSetting('seconv', '/se/seconv')")
        self.evaluate("root.saveSetting('nocrDatabase', '/se/Greek.nocr')")
        QTest.qWait(60)
        saved = self.dialog.state["pluginSettings"]
        self.assertEqual((saved["ocrEngine"], saved["seconv"], saved["nocrDatabase"]), ("nocr", "/se/seconv", "/se/Greek.nocr"))
        self.assertEqual(self.evaluate("root.ocrEngine"), "nocr")
        self.assertTrue(self.shown("seconvPath"))
        self.assertTrue(self.shown("nocrDatabasePath"))
        self.assertTrue(self.shown("nocrInstall"))
        self.assertFalse(self.shown("tesseractPath"))
        self.assertFalse(self.shown("tesseractInstall"))
        self.assertTrue(self.shown("nocrLanguageNote"))
        field = next(item for item in walk(self.top) if item.objectName() == "fallbackLanguage")
        self.assertFalse(field.property("enabled"))
        # Not ready until both the program and a database are found.
        self.evaluate("root.toolInfo = ({ ffmpeg: '', ffprobe: '', tesseract: '/t', languages: [], seconv: '/se/seconv', seconvVersion: '5.5.0', nocrDatabase: '' })")
        self.assertFalse(self.evaluate("root.engineReady"))
        self.evaluate("root.toolInfo = ({ ffmpeg: '', ffprobe: '', tesseract: '', languages: [], seconv: '/se/seconv', seconvVersion: '5.5.0', nocrDatabase: '/se/Latin.nocr' })")
        self.assertTrue(self.evaluate("root.engineReady"))
        self.evaluate("root.saveSetting('ocrEngine', 'tesseract')")
        QTest.qWait(60)
        self.assertTrue(self.shown("tesseractPath"))
        self.assertFalse(self.shown("seconvPath"))


if __name__ == "__main__":
    unittest.main()
