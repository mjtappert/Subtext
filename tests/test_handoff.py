"""Subtext in MediaFlo's plugin window: it answers every video a plugin sends it to read, even when no subtitles come
of it, so the plugin that asked never keeps waiting.

Needs MediaFlo 1.16.1 or later, found beside this checkout or at $MEDIAFLO, and FFmpeg; skipped otherwise."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, os.environ.get("MEDIAFLO", str(HERE.parent / "MediaFlo")))

try:
    from PySide6.QtCore import QSettings
    from PySide6.QtQml import QQmlEngine, QQmlExpression
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
    from mediaflo.plugins import Plugin, load_plugin
    from mediaflo.transcode import TranscoderDialog
    from mediaflo.ui import MainWindow
except ImportError as error:
    raise unittest.SkipTest(f"MediaFlo is not available: {error}")

APP = QApplication.instance() or QApplication([])
STATE = tempfile.TemporaryDirectory()
# Subtext remembers its queue; keep that out of the user's own MediaFlo data.
STATE_ROOT = patch("mediaflo.appsettings.state_root", return_value=Path(STATE.name))


def setUpModule():
    STATE_ROOT.start()


def tearDownModule():
    STATE_ROOT.stop()
    STATE.cleanup()
# A Blu-ray subtitle track the video doesn't really have, so reading it fails.
MISSING_TRACK = {"index": 5, "codec_name": "hdmv_pgs_subtitle", "tags": {"language": "eng"},
                 "disposition": {"forced": 0}, "languageLabel": "English"}



def walk(item):
    yield item
    for child in item.childItems():
        yield from walk(child)


class SetupTests(unittest.TestCase):
    """Subtext's settings tick off what a handoff from an encoder plugin needs."""

    def test_the_settings_list_what_the_handoff_needs(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        settings = QSettings(str(Path(folder.name) / "settings.ini"), QSettings.Format.IniFormat)
        dialog = TranscoderDialog(load_plugin(HERE), settings)
        self.addCleanup(dialog.deleteLater)
        answers = []
        owner = SimpleNamespace(settings=settings, ask_connect_plugins=lambda _plugin: answers.pop(0) and (
            MainWindow.set_plugins_isolated(owner, False) or True), plugin_dialogs={"subtext": dialog})
        dialog.owner = owner
        QTest.qWait(50)
        top = dialog.view.rootObject()
        root = next((item for item in walk(top) if item.property("job") is not None), top)
        evaluate = lambda expression: QQmlExpression(QQmlEngine.contextForObject(root), root, expression).evaluate()[0]
        evaluate("root.showSettings = true")
        QTest.qWait(20)

        def steps():
            return {item.objectName()[len("handoffStep_"):]: [part.property("text") for part in walk(item)
                                                              if part.objectName() == "handoffStepText"][0]
                    for item in walk(top) if item.objectName().startswith("handoffStep_")}

        self.assertTrue(dialog.state["pluginsIsolated"])
        self.assertEqual(steps(), {
            "connected": "Let plugins send each other files in MediaFlo.",
            "accepting": "Turn on \u201cAccept videos other plugins send\u201d below.",
            "reading": "Optional: turn on \u201cRead them right away\u201d below to read them in the background without asking.",
            "encoder": "In the encoder plugin, turn on its setting to accept subtitles other plugins send, so they go back to it."})
        self.assertNotIn("TME", " ".join(steps().values()))
        answers.append(True)
        self.assertTrue(dialog.askToConnectPlugins())
        dialog.setAcceptsFiles(True)
        dialog.savePluginSettings({"readReceived": True})
        QTest.qWait(20)
        self.assertEqual({name: text for name, text in steps().items() if name != "encoder"}, {
            "connected": "MediaFlo lets plugins send each other files.",
            "accepting": "Subtext accepts the videos other plugins send.",
            "reading": "They're read in the background as they arrive."})


class AnswerTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        settings = QSettings(str(self.root / "settings.ini"), QSettings.Format.IniFormat)
        entry = self.root / "Receiver.qml"
        entry.write_text("import QtQuick\nItem {}", encoding="utf-8")
        self.subtext = load_plugin(HERE)
        self.asker = Plugin("Encoder", entry, "encoder", receives=True)
        self.asking = TranscoderDialog(self.asker, settings)
        self.reading = TranscoderDialog(self.subtext, settings)
        for dialog in (self.asking, self.reading):
            self.addCleanup(dialog.deleteLater)
        owner = SimpleNamespace(plugins=[self.asker, self.subtext], settings=settings, tray=None,
                                isVisible=lambda: True, toast=lambda *args: None,
                                statusBar=lambda: SimpleNamespace(showMessage=lambda *args: None))
        owner.plugin_dialogs = {"encoder": self.asking, "subtext": self.reading}
        owner.plugin_window = lambda folder: self.reading if Path(folder) == HERE else self.asking
        owner.send_plugin_files = lambda *args: MainWindow.send_plugin_files(owner, *args)
        owner.broadcast_plugin_event = lambda *_args, **_kwargs: None
        self.asking.owner = self.reading.owner = owner
        MainWindow.set_plugins_isolated(owner, False)
        self.asking.setAcceptsFiles(True)
        self.reading.setAcceptsFiles(True)

    def send(self, video, read_right_away):
        self.reading.savePluginSettings({"readReceived": read_right_away, "outputFolder": str(self.root / "Read")})
        QTest.qWait(50)
        details = {"tracks": {str(video): [MISSING_TRACK["index"]]}, "sendBack": True}
        self.assertTrue(self.asking.sendFiles("subtext", [str(video)], details))
        for _ in range(1500):
            QTest.qWait(20)
            if self.asking.state["receivedFiles"]["serial"] and not self.reading.state["busy"]:
                break
        return self.asking.state["receivedFiles"]

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "needs FFmpeg")
    def test_a_video_that_cannot_be_read_is_answered_as_failed_with_no_files(self):
        video = self.root / "Harbor.Lights.2019.mkv"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=160x90:rate=24:duration=1",
                        "-c:v", "libx264", "-preset", "ultrafast", str(video)], check=True)
        scanned = TranscoderDialog._scanned

        def with_track(dialog, result):
            rows, failures = result
            return scanned(dialog, ([{**row, "subtitleTracks": [MISSING_TRACK]} for row in rows], failures))

        TranscoderDialog._scanned = with_track
        self.addCleanup(setattr, TranscoderDialog, "_scanned", scanned)

        answer = self.send(video, True)

        self.assertEqual(answer["from"], "subtext")
        self.assertEqual(answer["paths"], [])
        self.assertEqual(answer["details"]["subtitlesFor"], str(video))
        self.assertEqual(answer["details"]["status"], "failed")
        self.assertEqual(answer["details"]["failed"], 1)
        self.assertTrue(answer["details"]["reason"])

    def test_a_video_left_for_the_user_to_start_is_answered_as_waiting(self):
        video = self.root / "Harbor.Lights.2019.mkv"
        video.write_bytes(b"not really a video")

        answer = self.send(video, False)

        self.assertEqual(answer["paths"], [])
        self.assertEqual(answer["details"], {"subtitlesFor": str(video), "status": "waiting", "failed": 0, "reason": ""})


if __name__ == "__main__":
    unittest.main()


class QueueMemoryTests(unittest.TestCase):
    """Subtext's queue comes back the next session with the tracks left out and who sent each video."""

    def open(self, settings):
        dialog = TranscoderDialog(load_plugin(HERE), settings)
        self.addCleanup(dialog.close_for_shutdown)
        if not dialog.state.get("queueMemory"):
            self.skipTest("This MediaFlo can't remember plugin queues.")
        QTest.qWait(50)
        top = dialog.view.rootObject()
        root = next((item for item in walk(top) if item.property("job") is not None), top)

        def evaluate(expression):
            value = QQmlExpression(QQmlEngine.contextForObject(root), root, expression).evaluate()[0]
            return value.toVariant() if hasattr(value, "toVariant") else value
        return dialog, evaluate

    def test_the_queue_comes_back_unless_the_setting_is_off(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        settings = QSettings(str(root / "settings.ini"), QSettings.Format.IniFormat)
        video = root / "Film.mkv"
        video.write_bytes(b"video")
        with patch("mediaflo.appsettings.state_root", return_value=root / "state"):
            dialog, evaluate = self.open(settings)
            if not evaluate("root.supported"):
                self.skipTest("Subtext isn't supported here.")
            self.assertTrue(evaluate("root.remembersQueue"))
            dialog.set_state(inputs=[{"path": str(video), "name": video.name, "duration": 60.0, "subtitleTracks": []}])
            evaluate(f"root.skipped = ({{{str(video) + '|3'!r}: true, 'Gone.mkv|2': true}})")
            evaluate(f"root.sentBy = ({{{str(video)!r}: {{from: 'encoder', fromName: 'Encoder', sendBack: true}}}})")
            QTest.qWait(600)
            dialog.close_for_shutdown()
            dialog, evaluate = self.open(settings)
            self.assertEqual([row["path"] for row in dialog.state["inputs"]], [str(video)])
            self.assertEqual(evaluate("Object.keys(root.skipped)"), [str(video) + "|3"])
            self.assertTrue(evaluate(f"root.sentBy[{str(video)!r}].sendBack"))
            evaluate("root.setRememberQueue(false)")
            dialog.close_for_shutdown()
            dialog, evaluate = self.open(settings)
            self.assertEqual(dialog.state["inputs"], [])
