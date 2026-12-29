"""Every qsTr("%n …", "", count) in the plugin's QML has its English forms in locale/en.po, so MediaFlo 1.20.3 and
later show "1 line" rather than "1 lines" in English."""

import json
import os
import re
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, os.environ.get("MEDIAFLO", str(Path.home() / "Projects" / "MediaFlo")))

PLURAL = re.compile(r'qsTr\(\s*"((?:[^"\\]|\\.)*)"\s*,\s*"[^"]*"\s*,')


class EnglishPluralTests(unittest.TestCase):
    def test_every_counted_string_has_english_forms(self):
        from mediaflo.plugin_i18n import read_po
        english = read_po(HERE / "locale" / "en.po")
        counted = {json.loads('"' + text + '"') for path in HERE.glob("*.qml") for text in PLURAL.findall(path.read_text(encoding="utf-8"))}
        counted = {text for text in counted if "%n" in text}
        self.assertTrue(counted)
        missing = sorted(text for text in counted if not isinstance(english.get(text), list))
        self.assertEqual(missing, [], "Add these to locale/en.po")
        for text in counted:
            singular, plural = english[text]
            self.assertEqual(plural, text)
            self.assertIn("%n", singular)
