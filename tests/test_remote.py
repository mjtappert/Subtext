"""Subtext from MediaFlo on another computer: its queue, key settings, and main buttons are shared, and what the user
does there is done here as the window would.

Needs MediaFlo 1.17.0 or later, found beside this checkout or at $MEDIAFLO; skipped otherwise."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, os.environ.get("MEDIAFLO", str(HERE.parent / "MediaFlo")))

try:
    from PySide6.QtCore import QSettings, qInstallMessageHandler
    from PySide6.QtQml import QQmlEngine, QQmlExpression
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
    from mediaflo.plugins import load_plugin
    from mediaflo.transcode import TranscoderDialog
except ImportError as error:
    raise unittest.SkipTest(f"MediaFlo is not available: {error}")

APP = QApplication.instance() or QApplication([])


def walk(item):
    yield item
    for child in item.childItems():
        yield from walk(child)


def track(index, language, label):
    return {"index": index, "codec_name": "hdmv_pgs_subtitle", "tags": {"language": language}, "languageLabel": label}


class RemoteTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.warnings = []
        previous = qInstallMessageHandler(lambda _kind, _context, message: self.warnings.append(message))
        self.addCleanup(qInstallMessageHandler, previous)
        state_root = patch("mediaflo.appsettings.state_root", return_value=self.root / "state")
        state_root.start()
        self.addCleanup(state_root.stop)
        settings = QSettings(str(self.root / "settings.ini"), QSettings.Format.IniFormat)
        self.dialog = TranscoderDialog(load_plugin(HERE), settings)
        self.addCleanup(self.dialog.close_for_shutdown)
        if "remoteControl" not in self.dialog.state:
            self.skipTest("This MediaFlo can't be controlled from another computer.")
        QTest.qWait(50)
        top = self.dialog.view.rootObject()
        self.qml = next((item for item in walk(top) if item.property("job") is not None), top)
        if not self.evaluate("root.supported"):
            self.skipTest("Subtext isn't supported here.")
        self.films = [self.root / "Harbor.mkv", self.root / "Ridge.mkv"]
        for film in self.films:
            film.write_bytes(b"video")
        self.dialog.set_state(inputs=[
            {"path": str(self.films[0]), "name": "Harbor.mkv", "subtitleTracks": [track(3, "eng", "English"), track(4, "fra", "French")]},
            {"path": str(self.films[1]), "name": "Ridge.mkv", "subtitleTracks": [track(2, "eng", "English")]}])
        QTest.qWait(20)

    def evaluate(self, expression):
        value = QQmlExpression(QQmlEngine.contextForObject(self.qml), self.qml, expression).evaluate()[0]
        return value.toVariant() if hasattr(value, "toVariant") else value

    def setting(self, key):
        return next(setting for setting in self.dialog.remote_panel["settings"] if setting["key"] == key)

    def test_the_queue_settings_and_buttons_are_shared_and_used(self):
        panel = self.dialog.remote_panel
        self.assertEqual(panel["summary"], "2 videos · 3 tracks to read")
        self.assertEqual([(item["id"], item["title"], item["status"], item["level"]) for item in panel["items"]],
                         [(str(self.films[0]), "Harbor.mkv", "2 tracks to read", "muted"),
                          (str(self.films[1]), "Ridge.mkv", "1 tracks to read", "muted")])
        self.assertEqual([setting["key"] for setting in panel["settings"]],
                         ["language.eng", "language.fra", "ocrEngine", "fallbackLanguage", "saveTo", "captionsTag", "forcedTag", "overwrite"])
        self.assertEqual({action["key"]: (action["pick"], action["items"], action["enabled"]) for action in panel["actions"]},
                         {"add": ("files", False, True), "addFolder": ("folder", False, True), "start": ("", False, True),
                          "remove": ("", True, True), "clear": ("", False, True)})

        self.assertEqual(self.dialog.remote_request({"setting": "language.fra", "value": False}), (True, "Changed Read French."))
        self.assertEqual(self.evaluate("root.chosenJobs.length"), 2)
        self.assertFalse(self.setting("language.fra")["value"])
        self.assertTrue(self.dialog.remote_request({"setting": "saveTo", "value": "beside"})[0])
        self.assertTrue(self.dialog.remote_request({"setting": "overwrite", "value": True})[0])
        QTest.qWait(20)
        self.assertEqual(self.dialog.state["pluginSettings"]["saveTo"], "beside")
        self.assertIs(self.dialog.state["pluginSettings"]["overwrite"], True)
        self.assertEqual(self.setting("saveTo")["value"], "beside")

        self.evaluate("root.toolInfo = ({ ffmpeg: '', ffprobe: '', tesseract: '', languages: [] })")
        ok, message = self.dialog.remote_request({"action": "start"})
        self.assertFalse(ok)
        self.assertIn("Tesseract was not found", message)
        # With nOCR chosen from the other computer, it is seconv and the database that must be there.
        self.assertTrue(self.dialog.remote_request({"setting": "ocrEngine", "value": "nocr"})[0])
        QTest.qWait(20)
        self.assertEqual(self.setting("ocrEngine")["value"], "nocr")
        self.evaluate("root.toolInfo = ({ ffmpeg: '', ffprobe: '', tesseract: '/usr/bin/tesseract', languages: [], seconv: '', nocrDatabase: '' })")
        ok, message = self.dialog.remote_request({"action": "start"})
        self.assertFalse(ok)
        self.assertIn("seconv", message)
        self.assertFalse(self.evaluate("root.reading"))

        self.assertEqual(self.dialog.remote_request({"action": "remove", "items": [str(self.films[0])]}),
                         (True, "Sent “Remove” to Subtext."))
        self.assertEqual([row["path"] for row in self.dialog.state["inputs"]], [str(self.films[1])])
        self.assertEqual(self.evaluate("root.inputs.length"), 1)
        self.assertEqual([item["id"] for item in self.dialog.remote_panel["items"]], [str(self.films[1])])
        self.assertTrue(self.dialog.remote_request({"action": "clear"})[0])
        self.assertEqual(self.dialog.state["inputs"], [])
        self.assertFalse(next(action for action in self.dialog.remote_panel["actions"] if action["key"] == "clear")["enabled"])

        scanned = []

        def scan(dialog, paths):
            scanned.append(paths)
            dialog.scan = object()
        with patch.object(TranscoderDialog, "_scan", scan):
            self.assertTrue(self.dialog.remote_request({"action": "add", "paths": [str(self.films[0])]})[0])
            self.assertEqual(scanned, [[str(self.films[0])]])
            ok, message = self.dialog.remote_request({"action": "add", "paths": [str(self.films[1])]})
            self.assertEqual((ok, message), (False, "Subtext is busy. Try again in a moment."))
        self.dialog.scan = None
        self.assertEqual([warning for warning in self.warnings if "Subtext.qml" in warning], [])

    def test_a_running_read_shows_its_progress_and_blocks_changes(self):
        self.evaluate(f"root.results = ({{{str(self.films[0]) + '|3'!r}: {{ state: 'done', text: '', srt: 'a.srt' }},"
                      f" {str(self.films[0]) + '|4'!r}: {{ state: 'reading', text: '', srt: '' }}}})")
        self.evaluate("root.reading = true")
        QTest.qWait(20)
        harbor = self.dialog.remote_panel["items"][0]
        self.assertEqual((harbor["status"], harbor["level"]), ("Reading", "info"))
        self.assertAlmostEqual(harbor["progress"], 0.5)
        self.assertFalse(self.setting("language.eng")["enabled"])
        self.assertFalse(next(action for action in self.dialog.remote_panel["actions"] if action["key"] == "start")["enabled"])
        ok, _message = self.dialog.remote_request({"action": "start"})
        self.assertFalse(ok)
        self.evaluate("root.reading = false")
        self.assertEqual([warning for warning in self.warnings if "Subtext.qml" in warning], [])


if __name__ == "__main__":
    unittest.main()
