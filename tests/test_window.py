"""Subtext's window follows MediaFlo's plugin guide: a way back from Settings, Escape, a progress strip while reading,
a settings column of cards, and buttons that follow the Button labels setting.

Needs MediaFlo with plugin windows (found beside this checkout or at $MEDIAFLO); skipped otherwise."""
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
    from PySide6.QtCore import QSettings, Qt, qInstallMessageHandler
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
    return {"index": index, "codec_name": "hdmv_pgs_subtitle", "tags": {"language": language},
            "disposition": {"forced": 0}, "languageLabel": label}


class WindowTests(unittest.TestCase):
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
        self.dialog.resize(900, 700)
        self.dialog.show()
        QTest.qWait(80)
        self.top = self.dialog.view.rootObject()
        self.qml = next((item for item in walk(self.top) if item.property("job") is not None), self.top)
        if not self.evaluate("root.supported"):
            self.skipTest("Subtext isn't supported here.")
        video = self.root / "Harbor.mkv"
        video.write_bytes(b"video")
        self.dialog.set_state(inputs=[{"path": str(video), "name": "Harbor.mkv",
                                       "subtitleTracks": [track(3, "eng", "English"), track(4, "fra", "French")]}])
        QTest.qWait(30)

    def evaluate(self, expression):
        value = QQmlExpression(QQmlEngine.contextForObject(self.qml), self.qml, expression).evaluate()[0]
        return value.toVariant() if hasattr(value, "toVariant") else value

    def item(self, name):
        return next((item for item in walk(self.top) if item.objectName() == name), None)

    def shown(self, name):
        item = self.item(name)
        return item is not None and bool(item.isVisible())

    def test_settings_have_a_way_back_and_escape_closes_them(self):
        self.evaluate("root.showSettings = true")
        QTest.qWait(30)
        self.assertTrue(self.shown("subtextBack"))
        self.assertEqual(self.item("subtextBack").property("text"), "Back to the videos")
        self.item("subtextBack").metaObject().invokeMethod(self.item("subtextBack"), "clicked")
        QTest.qWait(30)
        self.assertFalse(self.evaluate("root.showSettings"))
        self.evaluate("root.showSettings = true")
        QTest.qWait(30)
        QTest.keyClick(self.dialog.view, Qt.Key.Key_Escape)
        QTest.qWait(30)
        self.assertFalse(self.evaluate("root.showSettings"))

    def test_settings_are_separate_cards_in_a_capped_column(self):
        self.dialog.resize(1600, 800)
        self.evaluate("root.showSettings = true")
        QTest.qWait(80)
        titles = [item.property("title") for item in walk(self.top) if item.property("title") is not None
                  and item.property("description") is not None and item.isVisible()]
        self.assertEqual(titles[:4], ["Reading", "Your own training files", "Advanced", "Saving"])
        self.assertLessEqual(self.evaluate("settingsColumn.width"), 820)

    def test_a_progress_strip_shows_while_reading(self):
        self.assertFalse(self.shown("subtextProgress"))
        self.evaluate("root.totalTracks = 4; root.finishedTracks = 1; root.reading = true")
        QTest.qWait(30)
        self.assertTrue(self.shown("subtextProgress"))
        self.assertEqual(self.item("subtextProgressPercent").property("text"), "25%")
        self.assertEqual(self.item("subtextStart").property("text"), "Stop")
        self.evaluate("root.showSettings = true")
        QTest.qWait(30)
        self.assertFalse(self.shown("subtextProgress"))
        self.evaluate("root.showSettings = false; root.reading = false")
        QTest.qWait(30)
        self.assertFalse(self.shown("subtextProgress"))

    def test_buttons_keep_their_labels_and_names(self):
        self.assertEqual(self.item("subtextClear").property("text"), "Clear list")
        self.assertEqual(self.item("subtextReview").property("text"), "Clean up subtitles…")
        self.assertEqual(self.item("subtextOpenFolder").property("text"), "Open folder")
        self.assertTrue(self.item("subtextTracks").property("text").endswith("\u25be"))
        self.assertTrue(self.item("subtextLanguages").property("text").endswith("\u25be"))
        self.assertIn("Ctrl+Enter", self.item("subtextStart").property("tip"))
        self.assertEqual([warning for warning in self.warnings if "Subtext.qml" in warning], [])


if __name__ == "__main__":
    unittest.main()
