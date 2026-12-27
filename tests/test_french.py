"""Every qsTr() string in the plugin's QML has French in locale/fr.po, so MediaFlo in French shows the plugin in
French too (MediaFlo 1.19.4 or later reads the catalog). Run with: python -m unittest discover -s tests"""
import ast
import json
import re
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
QS = re.compile(r'qsTr\(\s*"((?:[^"\\]|\\.)*)"')


def catalog(path):
    """{msgid: translation or [forms]} from a .po file."""
    found, entry, field = {}, {}, None
    for line in path.read_text(encoding="utf-8").splitlines() + [""]:
        line = line.strip()
        keyword = line.split(" ", 1)[0] if line[:1] not in ('"', "#", "") else ""
        if keyword == "msgid":
            if entry.get("msgid"):
                found[entry["msgid"]] = entry.get("msgstr") or [entry[key] for key in sorted(entry) if key.startswith("msgstr[")]
            entry = {}
        if keyword:
            field = keyword
            entry[field] = ast.literal_eval(line[len(keyword):].strip())
        elif line.startswith('"') and field:
            entry[field] += ast.literal_eval(line)
    if entry.get("msgid"):
        found[entry["msgid"]] = entry.get("msgstr") or [entry[key] for key in sorted(entry) if key.startswith("msgstr[")]
    return found


class FrenchTests(unittest.TestCase):
    def test_every_string_in_the_window_has_french(self):
        french = catalog(HERE / "locale" / "fr.po")
        strings = {json.loads('"' + text + '"') for path in HERE.glob("*.qml") for text in QS.findall(path.read_text(encoding="utf-8"))}
        missing = sorted(text for text in strings if not french.get(text))
        self.assertEqual(missing, [], "Add these to locale/fr.po")

    def test_placeholders_survive_translation(self):
        for english, translated in catalog(HERE / "locale" / "fr.po").items():
            forms = translated if isinstance(translated, list) else [translated]
            for number, form in enumerate(forms):
                for mark in set(re.findall(r"%\d|%n|\{[a-z_]+(?::[^}]*)?\}", english)):
                    # A singular form may say "this file" rather than "1 file", so only the plural must keep %n.
                    if mark == "%n" and number < len(forms) - 1:
                        continue
                    self.assertIn(mark, form, f"{english!r} → {form!r} lost {mark}")


if __name__ == "__main__":
    unittest.main()
