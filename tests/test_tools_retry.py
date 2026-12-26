"""When MediaFlo answers the tools question with "" because Tesseract was slow (MediaFlo 1.18.3 gives quick questions
two seconds), Subtext asks again until it has the answer.
Needs MediaFlo 1.17.0 or later, found beside this checkout or at $MEDIAFLO; skipped otherwise."""
import json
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
    from PySide6.QtCore import QSettings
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


class ToolsRetryTests(unittest.TestCase):
    def test_a_slow_answer_is_asked_for_again(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            answers = ["", "", json.dumps({"ffmpeg": "/usr/bin/ffmpeg", "ffprobe": "/usr/bin/ffprobe", "tesseract": "/usr/bin/tesseract",
                                           "languages": ["eng"], "version": "5.4.0", "defaultFolder": str(root)})]
            asked = []

            def query(dialog, name, options):
                if name != "tools":
                    return ""
                asked.append(name)
                return answers[min(len(asked) - 1, len(answers) - 1)]

            with patch("mediaflo.appsettings.state_root", return_value=root / "state"), \
                    patch.object(TranscoderDialog, "queryAction", query):
                dialog = TranscoderDialog(load_plugin(HERE), QSettings(str(root / "settings.ini"), QSettings.Format.IniFormat))
                self.addCleanup(dialog.close_for_shutdown)
                top = dialog.view.rootObject()
                qml = next((item for item in walk(top) if item.property("job") is not None), top)

                def evaluate(expression):
                    value = QQmlExpression(QQmlEngine.contextForObject(qml), qml, expression).evaluate()[0]
                    return value.toVariant() if hasattr(value, "toVariant") else value

                if not evaluate("root.supported"):
                    self.skipTest("Subtext isn't supported here.")
                evaluate("root.refreshTools()")
                for _ in range(80):
                    if evaluate("root.toolInfo.tesseract") == "/usr/bin/tesseract":
                        break
                    QTest.qWait(100)
            self.assertEqual(evaluate("root.toolInfo.tesseract"), "/usr/bin/tesseract")
            self.assertGreaterEqual(len(asked), 3)


if __name__ == "__main__":
    unittest.main()
