"""Hybrid reading and review: Tesseract's per-word confidence (from its TSV output), which lines are doubtful, nOCR's second
reading of those lines in "Both" mode and the choice between the two, the review files and saving a review into the SRT, and
the user's own Tesseract and nOCR training files. Programs are mocked, so none is needed; the real ones run in
RealHybridTests, which is skipped unless HYBRID_REAL=1.

The window tests need MediaFlo with plugin windows (found beside this checkout or at $MEDIAFLO)."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))

import subtext  # noqa: E402

HEADER = "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n"


def tsv(*pages):
    """Tesseract's TSV for pages given as [[(word, confidence)] per line]."""
    rows = [HEADER.rstrip("\n")]
    for number, lines in enumerate(pages, 1):
        rows.append(f"1\t{number}\t0\t0\t0\t0\t0\t0\t700\t200\t-1\t")
        for line_number, words in enumerate(lines, 1):
            rows.append(f"4\t{number}\t1\t1\t{line_number}\t0\t0\t0\t10\t10\t-1\t")
            for word_number, (word, confidence) in enumerate(words, 1):
                rows.append(f"5\t{number}\t1\t1\t{line_number}\t{word_number}\t0\t0\t10\t10\t{confidence}\t{word}")
    return "\n".join(rows) + "\n"


class Words:
    """A dictionary that knows the words it is given."""

    def __init__(self, *known):
        self.words = set(known)

    def known(self, word):
        return word.lower() in self.words


ENGLISH = Words("where", "are", "you", "going", "to", "the", "harbor", "before", "dark", "it", "will", "be", "raining", "soon",
                "she", "said", "don't", "don", "know", "hello", "world", "modern", "burn", "he", "is", "here", "we", "all",
                "fall", "down", "met", "love", "line", "first", "second", "and", "of", "or", "in", "a", "no")


class Host:
    def __init__(self, data=None):
        self.memory = {}
        self.cancelled = threading.Event()
        self.reports = []
        self.data_folder = data

    def report(self, status, fraction=None, speed=""):
        self.reports.append((status, fraction))


class Picture:
    """What read_pictures needs of a QImage."""

    def save(self, name):
        Path(name).write_bytes(b"png")


class TsvTests(unittest.TestCase):
    def test_words_and_confidences_come_back_per_picture_in_line_order(self):
        output = tsv([[("Where", 95.8), ("are", 90.0)], [("you", 80.5)]], [], [[("Hi", 99)]])
        pictures = subtext.parse_tsv(output, 3)
        self.assertEqual([[word for word, _ in line] for line in pictures[0]], [["Where", "are"], ["you"]])
        self.assertEqual(pictures[0][0][0], ("Where", 95.8))
        self.assertEqual(pictures[1], [])
        self.assertEqual(pictures[2], [[("Hi", 99.0)]])

    def test_pages_outside_the_list_empty_words_and_odd_rows_are_ignored(self):
        output = tsv([[("one", 90)]], [[("two", 91)]]) + "5\t9\t1\t1\t1\t1\t0\t0\t1\t1\t90\tghost\n5\t1\t1\t1\t5\t1\t0\t0\t1\t1\t90\t \nnot a row\n"
        pictures = subtext.parse_tsv(output, 2)
        self.assertEqual(pictures, [[[("one", 90.0)]], [[("two", 91.0)]]])

    def test_plain_text_is_not_tsv(self):
        self.assertIsNone(subtext.parse_tsv("hello\n\f", 1))
        self.assertIsNone(subtext.parse_tsv("", 1))

    def test_a_negative_confidence_counts_as_zero(self):
        self.assertEqual(subtext.parse_tsv(tsv([[("x", -1)]]), 1), [[[("x", 0.0)]]])

    def test_only_words_with_a_letter_or_digit_are_scored(self):
        lines = [[("Hi", 90.0), ("-", 3.0), ("|", 50.0), ("...", 2.0)], [("2", 70.0)]]
        self.assertEqual(subtext.lines_words(lines), [("Hi", 90.0), ("|", 50.0), ("2", 70.0)])


class BatchTests(unittest.TestCase):
    """read_pictures with details: every batch of the list file comes back with page_num from 1, and each picture's words must
    land on the picture they were read from, blank pictures skipped."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def run_reading(self, pictures, details):
        commands = []

        def run(command, cancelled, environment=None, on_line=None):
            commands.append(list(command))
            names = Path(command[1]).read_text(encoding="utf-8").split()
            # Each picture "says" its own number, with a confidence that is also its number.
            return tsv(*[[[(f"w{Path(name).stem}", int(Path(name).stem) % 100)]] for name in names])
        with patch.object(subtext, "run_cancellable", side_effect=run):
            texts = subtext.read_pictures(pictures, "/usr/bin/tesseract", "eng", str(self.root), threading.Event(), lambda done: None,
                                          details=details)
        return texts, commands

    def test_tsv_is_asked_for_only_when_details_are_wanted(self):
        pictures = [Picture()]
        _texts, commands = self.run_reading(pictures, [None])
        self.assertIn("tessedit_create_tsv=1", commands[0])
        commands = []
        with patch.object(subtext, "run_cancellable", side_effect=lambda command, *args, **kwargs: commands.append(list(command)) or "text\f"):
            self.assertEqual(subtext.read_pictures(pictures, "/t", "eng", str(self.root), threading.Event(), lambda done: None), ["text"])
        self.assertNotIn("tessedit_create_tsv=1", commands[0])

    def test_pictures_in_several_batches_keep_their_own_words(self):
        total = subtext.BATCH * 2 + 7
        pictures = [None if number % 9 == 4 else Picture() for number in range(total)]
        details = [None] * total
        texts, commands = self.run_reading(pictures, details)
        self.assertEqual(len(commands), -(-sum(1 for picture in pictures if picture is not None) // subtext.BATCH))
        self.assertGreater(len(commands), 1)
        for number, picture in enumerate(pictures):
            if picture is None:
                self.assertEqual((texts[number], details[number]), ("", None))
            else:
                self.assertEqual(texts[number], f"w{number:06d}")
                self.assertEqual(details[number], [(f"w{number:06d}", float(number % 100))])

    def test_the_text_is_what_the_plain_reading_gives(self):
        output = tsv([[("Where", 90), ("are", 80)], [("you", 70)]])
        with patch.object(subtext, "run_cancellable", return_value=output):
            details = [None]
            texts = subtext.read_pictures([Picture()], "/t", "eng", str(self.root), threading.Event(), lambda done: None, details=details)
        self.assertEqual(texts, ["Where are\nyou"])
        self.assertEqual(texts, [subtext.tidy("Where are\nyou\n\f")])

    def test_output_that_is_not_tsv_still_gives_the_text(self):
        details = [None]
        with patch.object(subtext, "run_cancellable", return_value="plain text\f"):
            texts = subtext.read_pictures([Picture()], "/t", "eng", str(self.root), threading.Event(), lambda done: None, details=details)
        self.assertEqual((texts, details), (["plain text"], [[]]))


class ScoringTests(unittest.TestCase):
    def test_a_sure_line_in_the_dictionary_is_fine(self):
        score = subtext.score_cue([("Where", 96), ("are", 95), ("you", 93)], "Where are you", ENGLISH)
        self.assertEqual((score["doubtful"], score["min"], score["mean"], score["unknown"]), (False, 93, 94.7, []))

    def test_one_unsure_word_makes_the_line_doubtful(self):
        self.assertTrue(subtext.score_cue([("Where", 96), ("are", 59), ("you", 93)], "Where are you", ENGLISH)["doubtful"])
        self.assertFalse(subtext.score_cue([("Where", 96), ("are", 60), ("you", 93)], "Where are you", ENGLISH)["doubtful"])

    def test_a_low_average_makes_the_line_doubtful_even_when_no_word_is_that_low(self):
        words = [("Where", 74), ("are", 74), ("you", 74)]
        self.assertTrue(subtext.score_cue(words, "Where are you", ENGLISH)["doubtful"])
        self.assertFalse(subtext.score_cue([(word, 75) for word, _ in words], "Where are you", ENGLISH)["doubtful"])

    def test_the_level_is_configurable(self):
        words = [("Where", 70), ("are", 90)]
        self.assertFalse(subtext.score_cue(words, "Where are", ENGLISH, level=60)["doubtful"])
        self.assertTrue(subtext.score_cue(words, "Where are", ENGLISH, level=80)["doubtful"])
        self.assertFalse(subtext.score_cue(words, "Where are", ENGLISH, level=40)["doubtful"])

    def test_a_word_missing_from_the_dictionary_makes_a_sure_line_doubtful(self):
        score = subtext.score_cue([("Where", 99), ("ore", 99), ("you", 99)], "Where ore you", ENGLISH)
        self.assertEqual((score["doubtful"], score["unknown"]), (True, ["ore"]))
        off = subtext.score_cue([("Where", 99), ("ore", 99), ("you", 99)], "Where ore you", ENGLISH, use_dictionary=False)
        self.assertEqual((off["doubtful"], off["unknown"]), (False, []))

    def test_names_numbers_single_letters_and_tags_are_not_counted(self):
        text = "<i>Zorblax</i> and R2-D2 met Kowalczyk in 1998, a x"
        self.assertEqual(subtext.unknown_words(text, ENGLISH), [])
        self.assertEqual(subtext.unknown_words("zorblax is here", ENGLISH), ["zorblax"])

    def test_a_line_in_capitals_is_checked_as_words(self):
        self.assertEqual(subtext.unknown_words("WE ALL FALL DOWN", ENGLISH), [])
        self.assertEqual(subtext.unknown_words("WE ALL FALL DOWNN", ENGLISH), ["downn"])

    def test_elisions_and_contractions_are_read_by_their_parts(self):
        french = Words("homme", "il", "est", "ici", "qu", "ai")
        self.assertEqual(subtext.unknown_words("l'homme qu'il est", french), [])
        self.assertEqual(subtext.unknown_words("l'hommx", french), ["l'hommx"])
        self.assertEqual(subtext.unknown_words("don't", ENGLISH), [])

    def test_without_a_dictionary_only_confidence_counts(self):
        self.assertEqual(subtext.unknown_words("zorblax", None), [])
        score = subtext.score_cue([("zorblax", 90)], "zorblax", None)
        self.assertFalse(score["doubtful"])

    def test_no_words_means_no_confidence(self):
        score = subtext.score_cue([], "From nOCR", ENGLISH)
        self.assertEqual((score["mean"], score["min"], score["doubtful"]), (None, None, False))

    def test_the_dictionary_follows_the_reading_language(self):
        self.assertEqual([subtext.spell_language(code) for code in ("eng", "fra", "eng+eng_custom", "deu_custom", "xxx", "chi_sim", "")],
                         ["en", "fr", "en", "de", "", "", ""])

    def test_the_real_dictionary_is_used_when_there_is_one(self):
        if not subtext.spell_available():
            self.skipTest("pyspellchecker isn't installed")
        english, french = subtext.dictionary_for("eng"), subtext.dictionary_for("fra")
        self.assertEqual(subtext.unknown_words("Where are you going, wrod?", english), ["wrod"])
        self.assertEqual(subtext.unknown_words("Où est l'homme, peut-être?", french), [])
        self.assertIsNone(subtext.dictionary_for("chi_sim"))

    def test_a_missing_dictionary_package_leaves_the_dictionary_out(self):
        with patch.dict(sys.modules, {"spellchecker": None}), patch.dict(subtext._dictionaries, {}, clear=True):
            self.assertIsNone(subtext.dictionary_for("eng"))


class AlignmentTests(unittest.TestCase):
    def test_cues_with_the_same_times_match_one_to_one(self):
        mine = [(1.0, 3.0), (4.0, 6.0)]
        self.assertEqual(subtext.align_cues(mine, [(1.0, 3.0, "a"), (4.0, 6.0, "b")]), [[0], [1]])

    def test_small_differences_in_the_times_are_tolerated(self):
        mine = [(1.0, 3.5), (4.0, 6.0)]
        other = [(1.04, 3.5, "a"), (3.8, 6.2, "b")]
        self.assertEqual(subtext.align_cues(mine, other), [[0], [1]])

    def test_one_cue_split_in_two_takes_both_in_order(self):
        mine = [(1.0, 5.0), (6.0, 8.0)]
        other = [(3.0, 5.0, "second"), (1.0, 3.0, "first"), (6.0, 8.0, "b")]
        self.assertEqual(subtext.align_cues(mine, other), [[1, 0], [2]])

    def test_a_cue_nocr_left_out_has_no_match(self):
        mine = [(1.0, 3.0), (4.0, 6.0), (7.0, 9.0)]
        other = [(1.0, 3.0, "a"), (7.0, 9.0, "c")]
        self.assertEqual(subtext.align_cues(mine, other), [[0], [], [1]])

    def test_a_cue_made_of_two_of_mine_matches_neither(self):
        mine = [(1.0, 3.0), (3.2, 5.0)]
        self.assertEqual(subtext.align_cues(mine, [(1.0, 5.0, "joined")]), [[], []])

    def test_a_cue_off_by_more_than_the_tolerance_has_no_match(self):
        self.assertEqual(subtext.align_cues([(1.0, 3.0)], [(2.0, 4.0, "late")]), [[]])
        self.assertEqual(subtext.align_cues([(1.0, 3.0)], [(3.3, 5.0, "after")]), [[]])

    def test_a_cue_that_only_touches_goes_to_the_nearest_one(self):
        self.assertEqual(subtext.align_cues([(1.0, 3.0), (5.0, 7.0)], [(3.2, 3.6, "gap"), (5.0, 7.0, "b")])[0], [])
        self.assertEqual(subtext.align_cues([(1.0, 3.0)], [(3.0, 3.3, "touch")])[0], [])
        self.assertEqual(subtext.align_cues([(1.0, 3.3)], [(3.0, 3.3, "end")])[0], [])

    def test_nothing_to_match(self):
        self.assertEqual(subtext.align_cues([], [(1, 2, "a")]), [])
        self.assertEqual(subtext.align_cues([(1.0, 2.0)], []), [[]])


class ChoiceTests(unittest.TestCase):
    def test_the_reading_with_fewer_unknown_words_wins(self):
        self.assertEqual(subtext.choose_reading("Where ore you", "Where are you", ENGLISH), ("nocr", False))
        self.assertEqual(subtext.choose_reading("Where are you", "Whore are yau", ENGLISH), ("tesseract", False))

    def test_a_tie_keeps_tesseract(self):
        self.assertEqual(subtext.choose_reading("Where ore you", "Where arr you", ENGLISH), ("tesseract", False))
        self.assertEqual(subtext.choose_reading("Where are you", "Where are yoo", Words("where", "are", "you", "yoo")), ("tesseract", False))

    def test_without_a_dictionary_tesseract_is_kept(self):
        self.assertEqual(subtext.choose_reading("Where ore you", "Where are you", None), ("tesseract", False))

    def test_the_same_words_agree_whatever_the_tags_capitals_or_spacing(self):
        self.assertEqual(subtext.choose_reading("Where are you?", "<i>where  are you</i>", ENGLISH), ("tesseract", True))
        self.assertEqual(subtext.choose_reading("I'm here", "I m here", ENGLISH), ("tesseract", True))

    def record(self, number, start, end, text, doubtful=True, mean=50, low=40):
        return {"number": number, "start": start, "end": end, "text": text, "engine": "tesseract", "mean": mean, "min": low,
                "unknown": subtext.unknown_words(text, ENGLISH), "doubtful": doubtful, "checked": False, "changed": False,
                "alt": None, "reviewed": "", "pictures": []}

    def test_doubtful_records_are_compared_and_the_engine_that_won_is_recorded(self):
        records = [self.record(1, 1.0, 3.0, "Where ore you"), self.record(2, 4.0, 6.0, "Hello wrold"),
                   self.record(3, 7.0, 9.0, "he is here", doubtful=False), self.record(4, 10.0, 12.0, "Where arr you"),
                   self.record(5, 13.0, 15.0, "Where are you")]
        nocr = [(1.0, 3.0, "Where are you"), (4.0, 6.0, "Hello wrold"), (7.0, 9.0, "he is hexe"), (10.0, 12.0, "Where ore you")]
        subtext.hybrid_choose(records, nocr, ENGLISH)
        first, second, third, fourth, fifth = records
        # nOCR had fewer unknown words: it won, and Tesseract's reading is kept as the alternative.
        self.assertEqual((first["engine"], first["text"], first["changed"], first["checked"], first["doubtful"]), ("nocr", "Where are you", True, True, False))
        self.assertEqual(first["alt"], {"engine": "tesseract", "text": "Where ore you"})
        # Both read the same: no longer doubtful, Tesseract's text stays.
        self.assertEqual((second["engine"], second["doubtful"], second["checked"], second["changed"]), ("tesseract", False, True, False))
        # Not doubtful: left alone, not even asked about.
        self.assertEqual((third["text"], third["checked"], third["alt"]), ("he is here", False, None))
        # A tie: Tesseract stays, and nOCR's reading is offered as the alternative.
        self.assertEqual((fourth["engine"], fourth["text"], fourth["doubtful"], fourth["alt"]), ("tesseract", "Where arr you", True, {"engine": "nocr", "text": "Where ore you"}))
        # No match in nOCR's cues: untouched and still doubtful.
        self.assertEqual((fifth["checked"], fifth["doubtful"], fifth["alt"]), (False, True, None))

    def test_a_split_cue_is_compared_as_the_joined_text(self):
        records = [self.record(1, 1.0, 5.0, "Where ore\nyou going")]
        subtext.hybrid_choose(records, [(1.0, 3.0, "Where are"), (3.0, 5.0, "you going")], ENGLISH)
        self.assertEqual((records[0]["text"], records[0]["engine"]), ("Where are\nyou going", "nocr"))

    def test_a_winner_with_words_still_unknown_stays_doubtful(self):
        records = [self.record(1, 1.0, 3.0, "Where arre youu")]
        subtext.hybrid_choose(records, [(1.0, 3.0, "Where arre you")], ENGLISH)
        self.assertEqual((records[0]["engine"], records[0]["doubtful"], records[0]["unknown"]), ("nocr", True, ["arre"]))


class SummaryTests(unittest.TestCase):
    def records(self, total, checked, changed, doubtful):
        found = []
        for number in range(total):
            was_checked = number < checked
            found.append({"checked": was_checked, "changed": was_checked and number < changed, "doubtful": number < doubtful})
        return found

    def test_the_hybrid_summary_names_every_number(self):
        summary = subtext.make_summary(self.records(412, 14, 9, 3), "both")
        self.assertEqual(summary["text"], "Read 412 lines: 398 by Tesseract, 14 checked with nOCR (9 changed). 3 lines still doubtful.")
        self.assertEqual((summary["lines"], summary["checked"], summary["changed"], summary["doubtful"]), (412, 14, 9, 3))

    def test_one_line_and_none_are_said_in_the_singular_and_plainly(self):
        self.assertTrue(subtext.make_summary(self.records(5, 2, 1, 1), "both")["text"].endswith("1 line still doubtful."))
        self.assertTrue(subtext.make_summary(self.records(5, 2, 1, 0), "both")["text"].endswith("No lines still doubtful."))
        self.assertTrue(subtext.make_summary(self.records(1, 0, 0, 0), "tesseract")["text"].startswith("Read 1 line with Tesseract."))

    def test_without_nocr_it_says_so_and_that_tesseracts_reading_was_kept(self):
        text = subtext.make_summary(self.records(412, 0, 0, 3), "both", nocr_missing=True)["text"]
        self.assertEqual(text, "Read 412 lines with Tesseract. nOCR isn't installed, doubtful lines were kept as Tesseract read them. 3 lines still doubtful.")

    def test_a_failed_nocr_says_why(self):
        text = subtext.make_summary(self.records(10, 0, 0, 2), "both", nocr_failed="seconv failed: 1")["text"]
        self.assertIn("nOCR couldn't read this track (seconv failed: 1), so doubtful lines were kept as Tesseract read them.", text)

    def test_nothing_doubtful_needed_no_second_look(self):
        self.assertEqual(subtext.make_summary(self.records(10, 0, 0, 0), "both")["text"],
                         "Read 10 lines with Tesseract. None needed a second look from nOCR. No lines still doubtful.")

    def test_tesseract_alone_says_how_many_look_doubtful(self):
        self.assertEqual(subtext.make_summary(self.records(412, 0, 0, 3), "tesseract")["text"], "Read 412 lines with Tesseract. 3 lines look doubtful.")
        self.assertEqual(subtext.make_summary(self.records(412, 0, 0, 0), "tesseract")["text"], "Read 412 lines with Tesseract. No doubtful lines.")


EVENTS = [{"start": 1.0, "end": 3.0, "images": [(0, 0)]}, {"start": 4.0, "end": 6.0, "images": [(0, 0)]},
          {"start": 7.0, "end": 9.0, "images": [(0, 0)]}, {"start": 10.0, "end": 12.0, "images": [(0, 0)]}]
READINGS = [("Where are you", [("Where", 96), ("are", 95), ("you", 94)]),
            ("Where ore you", [("Where", 45), ("ore", 90), ("you", 90)]),
            ("he is here", [("he", 90), ("is", 80), ("here", 72)]),
            ("Hello wrold", [("Hello", 95), ("wrold", 91)])]


class ReadingTests(unittest.TestCase):
    """read_track in all three engine modes, with the pictures, Tesseract, FFmpeg and seconv mocked."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.data = self.root / "data"
        self.video = self.root / "Harbor.mkv"
        self.video.write_bytes(b"video")
        self.database = self.root / "Latin.nocr"
        self.database.write_bytes(b"x")
        self.commands = []
        self.nocr_srt = ""
        self.tools = {"ffmpeg": "/usr/bin/ffmpeg", "ffprobe": "/usr/bin/ffprobe", "tesseract": "/usr/bin/tesseract", "languages": ["eng", "fra"],
                      "version": "5.5.0", "seconv": "/se/seconv", "seconvVersion": "5.5.0", "nocrDatabase": str(self.database), "defaultFolder": ""}
        self.options = {"path": str(self.video), "index": 3, "kind": "PGS", "language": "eng", "ocrEngine": "both", "folder": str(self.root / "out"),
                        "keepPictures": False}
        for patcher in (patch.object(subtext, "tools", side_effect=lambda options, memory, host=None: dict(self.tools)),
                        patch.object(subtext, "pgs_events", return_value=[dict(event) for event in EVENTS]),
                        patch.object(subtext, "ink_picture", return_value=Picture()),
                        patch.object(subtext, "source_picture", return_value=Picture()),
                        patch.object(subtext, "dictionary_for", return_value=ENGLISH),
                        patch.object(subtext, "read_pictures", side_effect=self.read_pictures),
                        patch.object(subtext, "run_cancellable", side_effect=self.fake_run)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def read_pictures(self, pictures, tesseract, language, folder, cancelled, progress, workers=1, memory=None, keep=False, tessdata="", details=None):
        self.read_with = {"language": language, "tessdata": tessdata, "keep": keep}
        for number in range(len(pictures)):
            Path(folder, f"{number:06d}.png").write_bytes(b"png")
            details[number] = READINGS[number][1]
        progress(1)
        return [reading[0] for reading in READINGS]

    def fake_run(self, command, cancelled, environment=None, on_line=None):
        self.commands.append(list(command))
        if command[0].endswith("ffmpeg"):
            Path(command[-1]).write_bytes(b"picture subtitles")
            return ""
        if not self.nocr_srt:
            raise RuntimeError("seconv failed: 1")
        out = next(argument.split(":", 1)[1] for argument in command if argument.startswith("--output-folder:"))
        (Path(out) / "track.srt").write_text(self.nocr_srt, encoding="utf-8")
        return ""

    NOCR = ("1\n00:00:01,000 --> 00:00:03,000\nWhere are you\n\n2\n00:00:04,000 --> 00:00:06,000\nWhere are you\n\n"
            "3\n00:00:07,000 --> 00:00:09,000\nhe is hexe\n\n4\n00:00:10,000 --> 00:00:12,000\nHello world\n")

    def read(self, host=None, **options):
        host = host or Host(self.data)
        return json.loads(subtext.action("read", {**self.options, **options}, host)), host

    def cues(self, result):
        return subtext.parse_srt(Path(result["srt"]).read_text(encoding="utf-8"))

    def test_both_mode_asks_nocr_only_about_doubtful_lines_and_keeps_the_better_reading(self):
        self.nocr_srt = self.NOCR
        result, host = self.read()
        # Lines 2 (low confidence) and 4 (a word not in the dictionary) were doubtful; 3 has an average of 80.7 and a minimum of 72.
        self.assertEqual([cue[2] for cue in self.cues(result)], ["Where are you", "Where are you", "he is here", "Hello world"])
        self.assertEqual((result["cues"], result["checked"], result["changed"], result["doubtful"]), (4, 2, 2, 0))
        self.assertEqual(result["summary"], "Read 4 lines: 2 by Tesseract, 2 checked with nOCR (2 changed). No lines still doubtful.")
        seconv = [command for command in self.commands if command[0] == "/se/seconv"]
        self.assertEqual(len(seconv), 1)
        self.assertIn("--ocr-engine:nocr", seconv[0])
        self.assertEqual(self.read_with["language"], "eng")

    def test_nothing_doubtful_never_starts_seconv(self):
        self.nocr_srt = self.NOCR
        good = [("Where are you", [("Where", 96), ("are", 95), ("you", 94)])] * 4
        with patch.object(sys.modules[__name__], "READINGS", good):
            result, _host = self.read()
        self.assertEqual(result["checked"], 0)
        self.assertEqual([command[0] for command in self.commands if command[0] == "/se/seconv"], [])
        self.assertIn("None needed a second look from nOCR", result["summary"])

    def test_the_sidecar_records_each_cue_and_sits_in_the_data_folder_not_beside_the_video(self):
        self.nocr_srt = self.NOCR
        result, host = self.read()
        side = subtext.sidecar_path(host, result["srt"])
        self.assertEqual(side.parent, self.data / "review")
        self.assertEqual(sorted(path.name for path in self.root.iterdir() if path.suffix in (".json", ".srt")), [])
        content = json.loads(side.read_text(encoding="utf-8"))
        self.assertEqual((content["srt"], content["video"], content["engine"], content["language"]), (result["srt"], str(self.video), "both", "eng"))
        cues = content["cues"]
        self.assertEqual([cue["number"] for cue in cues], [1, 2, 3, 4])
        self.assertEqual([cue["engine"] for cue in cues], ["tesseract", "nocr", "tesseract", "nocr"])
        self.assertEqual((cues[1]["min"], cues[1]["mean"], cues[1]["alt"]), (None, None, {"engine": "tesseract", "text": "Where ore you"}))
        self.assertEqual((cues[0]["min"], cues[0]["mean"], cues[0]["doubtful"], cues[0]["checked"]), (94, 95.0, False, False))
        self.assertEqual(content["summary"]["text"], result["summary"])
        self.assertEqual(subtext.read_sidecar(host, result["srt"])["cues"], cues)
        self.assertIsNone(subtext.read_sidecar(host, self.root / "other.srt"))

    def test_without_nocr_installed_doubtful_lines_stay_as_tesseract_read_them(self):
        self.tools.update(seconv="", nocrDatabase="")
        result, _host = self.read()
        self.assertEqual([cue[2] for cue in self.cues(result)], ["Where are you", "Where ore you", "he is here", "Hello wrold"])
        self.assertEqual(result["doubtful"], 2)
        self.assertEqual(result["summary"], "Read 4 lines with Tesseract. nOCR isn't installed, doubtful lines were kept as Tesseract read them. 2 lines still doubtful.")
        self.assertEqual([command for command in self.commands if command[0] == "/se/seconv"], [])

    def test_a_failing_nocr_keeps_tesseracts_reading_and_says_why(self):
        self.nocr_srt = ""
        result, _host = self.read()
        self.assertEqual(result["doubtful"], 2)
        self.assertIn("nOCR couldn't read this track (seconv failed: 1), so doubtful lines were kept as Tesseract read them.", result["summary"])

    def test_stopping_during_nocr_stops_the_track(self):
        def run(command, cancelled, environment=None, on_line=None):
            if command[0] == "/se/seconv":
                raise subtext.Cancelled()
            Path(command[-1]).write_bytes(b"x")
            return ""
        with patch.object(subtext, "run_cancellable", side_effect=run):
            with self.assertRaisesRegex(RuntimeError, "Stopped"):
                self.read()
        self.assertFalse((self.root / "out").exists() and list((self.root / "out").glob("*.srt")))
        self.assertEqual(list((self.data / "pictures").iterdir()), [])

    def test_tesseract_alone_scores_every_line_and_never_starts_seconv(self):
        result, host = self.read(ocrEngine="tesseract")
        self.assertEqual([command[0] for command in self.commands if command[0] == "/se/seconv"], [])
        self.assertEqual(result["summary"], "Read 4 lines with Tesseract. 2 lines look doubtful.")
        self.assertEqual(result["doubtful"], 2)
        self.assertEqual([cue[2] for cue in self.cues(result)], ["Where are you", "Where ore you", "he is here", "Hello wrold"])
        self.assertEqual(json.loads(subtext.query("review", {"srt": result["srt"]}, host))["doubtful"][0]["number"], 2)

    def test_the_default_engine_is_tesseract(self):
        options = {key: value for key, value in self.options.items() if key != "ocrEngine"}
        host = Host(self.data)
        result = json.loads(subtext.action("read", options, host))
        self.assertEqual(result["summary"], "Read 4 lines with Tesseract. 2 lines look doubtful.")

    def test_pictures_of_doubtful_lines_are_kept_for_review_whatever_keep_pictures_says(self):
        self.nocr_srt = ""
        result, host = self.read(keepPictures=False)
        self.assertEqual(result["pictures"], "")
        index = Path(result["reviewPictures"])
        self.assertEqual(index.parent.parent, self.data / "pictures")
        listed = json.loads(index.read_text(encoding="utf-8"))["cues"]
        self.assertEqual([cue["number"] for cue in listed], [2, 4])
        self.assertEqual(sorted(path.name for path in index.parent.glob("*.png")),
                         ["000001-source.png", "000001.png", "000003-source.png", "000003.png"])
        state = subtext.review_state(host, result["srt"])
        self.assertEqual([cue["number"] for cue in state["doubtful"]], [2, 4])
        self.assertTrue(all(Path(picture[kind]).is_file() for cue in state["doubtful"] for picture in cue["pictures"] for kind in ("source", "read")))

    def test_with_keep_pictures_on_all_pictures_are_kept_for_clean_up_subtitles(self):
        result, _host = self.read(keepPictures=True, ocrEngine="tesseract")
        index = Path(result["pictures"])
        self.assertEqual(result["reviewPictures"], "")
        self.assertEqual([cue["number"] for cue in json.loads(index.read_text(encoding="utf-8"))["cues"]], [1, 2, 3, 4])
        self.assertEqual(len(list(index.parent.glob("*-source.png"))), 4)

    def test_nothing_doubtful_and_pictures_not_kept_leaves_no_pictures(self):
        good = [("Where are you", [("Where", 96), ("are", 95), ("you", 94)])] * 4
        with patch.object(sys.modules[__name__], "READINGS", good):
            result, _host = self.read(keepPictures=False, ocrEngine="tesseract")
        self.assertEqual((result["pictures"], result["reviewPictures"], result["doubtful"]), ("", "", 0))
        self.assertEqual(list((self.data / "pictures").iterdir()), [])

    def test_the_threshold_and_the_dictionary_are_options(self):
        strict, _host = self.read(ocrEngine="tesseract", doubtLevel=95, overwrite=True)
        self.assertEqual(strict["doubtful"], 4)
        lax, _host = self.read(ocrEngine="tesseract", doubtLevel=10, doubtDictionary=False, overwrite=True)
        self.assertEqual(lax["doubtful"], 0)

    def test_nocr_alone_is_read_as_before(self):
        self.nocr_srt = self.NOCR
        result, _host = self.read(ocrEngine="nocr", nocrDatabase=str(self.database))
        self.assertEqual(result["language"], "nocr")
        self.assertNotIn("summary", result)

    def test_progress_runs_forward_across_both_readings(self):
        self.nocr_srt = self.NOCR
        _result, host = self.read()
        fractions = [fraction for _status, fraction in host.reports if fraction is not None]
        self.assertEqual(fractions, sorted(fractions))
        self.assertTrue(any("nOCR" in status for status, _ in host.reports))

    def test_a_languages_setting_picks_what_a_track_is_read_with(self):
        self.tools["languages"] = ["eng", "eng_custom", "fra"]
        self.read(ocrEngine="tesseract", tessLanguages="eng+eng_custom")
        self.assertEqual(self.read_with["language"], "eng+eng_custom")
        self.read(ocrEngine="tesseract", tessLanguages="fra=fra, eng_custom", overwrite=True)
        self.assertEqual(self.read_with["language"], "eng_custom")
        self.read(ocrEngine="tesseract", tessLanguages="fra_custom", overwrite=True)
        self.assertEqual(self.read_with["language"], "eng")


class ReviewTests(unittest.TestCase):
    SRT = ("1\n00:00:01,000 --> 00:00:03,000\nWhere are you\n\n2\n00:00:04,000 --> 00:00:06,000\nWhere ore you\nline two\n\n"
           "3\n00:00:07,000 --> 00:00:09,000\n<i>he is hexe</i>\n\n4\n00:00:10,000 --> 00:00:12,000\nHello wrold\n\n")

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.host = Host(self.root / "data")
        self.srt = self.root / "Harbor.en.srt"
        self.srt.write_text(self.SRT, encoding="utf-8")
        pictures = self.root / "data" / "pictures" / "abc"
        pictures.mkdir(parents=True)
        for name in ("000001-source.png", "000001.png"):
            (pictures / name).write_bytes(b"png")
        cues = []
        for number, (start, end, text) in enumerate([(1, 3, "Where are you"), (4, 6, "Where ore you\nline two"), (7, 9, "<i>he is hexe</i>"), (10, 12, "Hello wrold")], 1):
            cues.append({"number": number, "start": start, "end": end, "text": text, "engine": "tesseract", "mean": 60.0, "min": 40.0,
                         "unknown": [], "doubtful": number in (2, 3, 4), "checked": False, "changed": False, "alt": None, "reviewed": "",
                         "pictures": [{"source": "000001-source.png", "read": "000001.png"}] if number == 2 else []})
        cues[1]["alt"] = {"engine": "nocr", "text": "Where are you\nline two"}
        records = cues
        self.summary = subtext.make_summary(records, "tesseract")
        subtext.write_sidecar(self.host, self.srt, {"version": 1, "srt": str(self.srt), "video": "", "language": "eng", "engine": "tesseract",
                                                    "pictures": str(pictures), "summary": self.summary, "cues": records})

    def test_the_review_lists_only_doubtful_lines_with_their_pictures_alternative_and_time(self):
        state = json.loads(subtext.query("review", {"srt": str(self.srt)}, self.host))
        self.assertEqual([cue["number"] for cue in state["doubtful"]], [2, 3, 4])
        second = state["doubtful"][0]
        self.assertEqual(second["time"], "00:00:04,000 → 00:00:06,000")
        self.assertEqual(second["alt"], {"engine": "nocr", "text": "Where are you\nline two"})
        self.assertTrue(second["pictures"][0]["source"].endswith("000001-source.png"))
        self.assertEqual((state["total"], state["name"], state["summary"]), (4, "Harbor.en.srt", self.summary["text"]))

    def test_a_picture_that_is_gone_is_left_empty(self):
        for path in (self.root / "data" / "pictures" / "abc").glob("*.png"):
            path.unlink()
        self.assertEqual(subtext.review_state(self.host, self.srt)["doubtful"][0]["pictures"], [{"source": "", "read": ""}])

    def test_an_unknown_file_has_nothing_to_review(self):
        self.assertEqual(subtext.review_state(self.host, self.root / "none.srt")["doubtful"], [])
        answer = json.loads(subtext.query("review-save", {"srt": str(self.root / "none.srt"), "edits": {"1": "x"}}, self.host))
        self.assertIn("nothing to review", answer["error"])

    def test_saving_rewrites_only_the_edited_text_and_keeps_numbers_and_times(self):
        answer = subtext.apply_review(self.host, self.srt, {"2": "Where are you\nsecond line", "4": "Hello world"}, [3])
        text = self.srt.read_text(encoding="utf-8")
        self.assertEqual(text, self.SRT.replace("Where ore you\nline two", "Where are you\nsecond line").replace("Hello wrold", "Hello world"))
        self.assertEqual((answer["saved"], answer["skipped"], answer["remaining"]), (2, 0, 0))
        self.assertEqual([(cue[0], cue[1]) for cue in subtext.parse_srt(text)], [(1.0, 3.0), (4.0, 6.0), (7.0, 9.0), (10.0, 12.0)])
        # Cue 3 was only accepted: its text, tags and all, is untouched.
        self.assertIn("<i>he is hexe</i>", text)
        content = subtext.read_sidecar(self.host, self.srt)
        self.assertEqual([(cue["doubtful"], cue["reviewed"], cue["engine"]) for cue in content["cues"]],
                         [(False, "", "tesseract"), (False, "edited", "edited"), (False, "fine", "tesseract"), (False, "edited", "edited")])
        self.assertEqual(content["cues"][1]["text"], "Where are you\nsecond line")
        self.assertEqual(content["summary"]["doubtful"], 0)
        self.assertEqual(subtext.review_state(self.host, self.srt)["doubtful"], [])

    def test_lines_not_decided_stay_doubtful(self):
        answer = subtext.apply_review(self.host, self.srt, {"4": "Hello world"}, [])
        self.assertEqual(answer["remaining"], 2)
        self.assertEqual([cue["number"] for cue in subtext.review_state(self.host, self.srt)["doubtful"]], [2, 3])
        self.assertIn("2 lines look doubtful", answer["summary"])

    def test_accepting_alone_does_not_touch_the_file(self):
        before = self.srt.stat().st_mtime_ns
        answer = subtext.apply_review(self.host, self.srt, {}, [2, 3])
        self.assertEqual((answer["saved"], answer["remaining"]), (0, 1))
        self.assertEqual((self.srt.read_text(encoding="utf-8"), self.srt.stat().st_mtime_ns), (self.SRT, before))

    def test_windows_line_endings_and_a_missing_final_newline_are_kept(self):
        self.srt.write_bytes(self.SRT.rstrip("\n").replace("\n", "\r\n").encode("utf-8"))
        subtext.apply_review(self.host, self.srt, {"4": "Hello world"}, [])
        data = self.srt.read_bytes().decode("utf-8")
        self.assertTrue(data.endswith("Hello world"))
        self.assertNotIn("\r\r", data)
        self.assertEqual(data.count("\r\n"), self.SRT.rstrip("\n").count("\n"))

    def test_a_file_changed_since_is_not_overwritten_blindly(self):
        self.srt.write_text(self.SRT.replace("00:00:04,000", "00:00:04,500"), encoding="utf-8")
        answer = subtext.apply_review(self.host, self.srt, {"2": "Where are you", "4": "Hello world"}, [])
        self.assertEqual((answer["saved"], answer["skipped"]), (1, 1))
        text = self.srt.read_text(encoding="utf-8")
        self.assertIn("Where ore you", text)
        self.assertIn("Hello world", text)
        # The line that could not be placed is still doubtful.
        self.assertIn(2, [cue["number"] for cue in subtext.review_state(self.host, self.srt)["doubtful"]])

    def test_blank_edits_and_blank_lines_in_an_edit_are_not_written(self):
        answer = subtext.apply_review(self.host, self.srt, {"2": "  \n ", "4": "Hello\n\n  world  "}, [])
        self.assertEqual((answer["saved"], answer["skipped"]), (1, 1))
        text = self.srt.read_text(encoding="utf-8")
        self.assertIn("Where ore you\nline two", text)
        self.assertIn("4\n00:00:10,000 --> 00:00:12,000\nHello\nworld\n", text)

    def test_the_save_goes_through_the_worker_query(self):
        answer = json.loads(subtext.query("review-save", {"srt": str(self.srt), "edits": {"4": "Hello world"}, "accepted": [2, 3]}, self.host))
        self.assertEqual((answer["saved"], answer["remaining"]), (1, 0))
        self.assertIn("Hello world", self.srt.read_text(encoding="utf-8"))

    def test_a_save_leaves_no_partial_file_behind(self):
        subtext.apply_review(self.host, self.srt, {"4": "Hello world"}, [])
        self.assertEqual(sorted(path.name for path in self.root.iterdir() if path.is_file()), ["Harbor.en.srt"])

    def test_old_review_files_are_pruned(self):
        with patch.object(subtext, "SIDECARS_KEPT", 3):
            for number in range(6):
                subtext.write_sidecar(self.host, self.root / f"{number}.srt", {"srt": number, "cues": []})
        self.assertEqual(len(list((self.root / "data" / "review").glob("*.json"))), 3)


class OwnLanguageTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.data = self.root / "data"
        self.reports = []
        self.cancelled = threading.Event()

    def add(self, *names, content=b"model"):
        paths = []
        for name in names:
            path = self.root / "mine" / name
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(content)
            paths.append(path)
        return subtext.add_own_languages(self.data, paths, self.cancelled, lambda text, fraction=None: self.reports.append(text))

    def test_files_are_copied_listed_as_your_own_and_removable(self):
        done = self.add("eng_custom.traineddata", "fra_custom.traineddata")
        self.assertEqual(sorted(done["languages"]), ["eng_custom", "fra_custom"])
        self.assertEqual((self.data / "tesseract" / "tessdata" / "eng_custom.traineddata").read_bytes(), b"model")
        listed = {entry["code"]: entry for entry in subtext.tess_installed(self.data)}
        self.assertEqual([listed[code]["own"] for code in ("eng_custom", "fra_custom")], [True, True])
        self.assertEqual(subtext.remove_languages(self.data, ["eng_custom"]), {"removed": ["eng_custom"]})
        self.assertEqual([entry["code"] for entry in subtext.tess_installed(self.data)], ["fra_custom"])
        self.assertEqual(subtext.tess_record(self.data)["languages"].get("eng_custom"), None)

    def test_downloaded_languages_are_not_marked_as_your_own(self):
        folder = self.data / "tesseract" / "tessdata"
        folder.mkdir(parents=True)
        (folder / "eng.traineddata").write_bytes(b"d")
        subtext.save_tess_record(self.data, {"languages": {"eng": {"sha": "x", "size": 1, "quality": "fast"}}})
        self.add("eng_custom.traineddata")
        listed = {entry["code"]: entry["own"] for entry in subtext.tess_installed(self.data)}
        self.assertEqual(listed, {"eng": False, "eng_custom": True})

    def test_a_file_cannot_replace_downloaded_data_but_can_replace_an_earlier_own_file(self):
        folder = self.data / "tesseract" / "tessdata"
        folder.mkdir(parents=True)
        (folder / "eng.traineddata").write_bytes(b"downloaded")
        subtext.save_tess_record(self.data, {"languages": {"eng": {"sha": "x", "size": 10, "quality": "best"}}})
        with self.assertRaisesRegex(subtext.InstallError, "already installed from tessdata"):
            self.add("eng.traineddata")
        self.assertEqual((folder / "eng.traineddata").read_bytes(), b"downloaded")
        self.add("eng_custom.traineddata", content=b"one")
        self.add("eng_custom.traineddata", content=b"two")
        self.assertEqual((folder / "eng_custom.traineddata").read_bytes(), b"two")

    def test_other_files_empty_files_and_missing_files_are_explained(self):
        with self.assertRaisesRegex(subtext.InstallError, "not Tesseract language data"):
            self.add("notes.txt")
        with self.assertRaisesRegex(subtext.InstallError, "is empty"):
            self.add("empty_custom.traineddata", content=b"")
        with self.assertRaisesRegex(subtext.InstallError, "No file was chosen"):
            subtext.add_own_languages(self.data, [], self.cancelled, lambda *args: None)
        with self.assertRaisesRegex(subtext.InstallError, "was not found"):
            subtext.add_own_languages(self.data, [self.root / "gone.traineddata"], self.cancelled, lambda *args: None)
        with self.assertRaisesRegex(subtext.InstallError, "not the name of a language"):
            self.add("bad name.traineddata")
        self.assertEqual(subtext.tess_installed(self.data), [])

    def test_the_worker_actions_add_and_remove(self):
        host = Host(self.data)
        path = self.root / "mine.traineddata"
        path.write_bytes(b"model")
        done = json.loads(subtext.action("tess-install-own", {"files": [str(path)]}, host))
        self.assertEqual(done["languages"], ["mine"])
        self.assertEqual(json.loads(subtext.action("tess-remove-languages", {"languages": ["mine"]}, host)), {"removed": ["mine"]})
        (self.root / "x.txt").write_text("text")
        with self.assertRaisesRegex(RuntimeError, "not Tesseract language data"):
            subtext.action("tess-install-own", {"files": [str(self.root / "x.txt")]}, host)


class LanguageRuleTests(unittest.TestCase):
    INSTALLED = ["eng", "eng_custom", "fra", "deu"]

    def test_plus_syntax_is_validated_against_the_installed_names(self):
        rules, problems = subtext.parse_language_rules("eng+eng_custom", self.INSTALLED)
        self.assertEqual((rules, problems), ({"eng": "eng+eng_custom"}, []))
        rules, problems = subtext.parse_language_rules("eng+nothere", self.INSTALLED)
        self.assertEqual((rules, problems), ({}, ["nothere isn't installed."]))
        self.assertEqual(subtext.parse_language_rules("eng++fra", self.INSTALLED)[1][0], "eng++fra is not a language name. Write names joined with +, such as eng+eng_custom.")
        self.assertEqual(subtext.parse_language_rules("../x", self.INSTALLED)[0], {})

    def test_several_entries_and_the_explicit_language(self):
        rules, problems = subtext.parse_language_rules("eng+eng_custom, fra=fra+deu  deu", self.INSTALLED)
        self.assertEqual((rules, problems), ({"eng": "eng+eng_custom", "fra": "fra+deu", "deu": "deu"}, []))

    def test_empty_means_automatic(self):
        self.assertEqual(subtext.parse_language_rules("  ", self.INSTALLED), ({}, []))

    def test_an_entry_is_for_the_language_before_the_underscore(self):
        self.assertEqual(subtext.parse_language_rules("eng_custom", self.INSTALLED)[0], {"eng": "eng_custom"})

    def test_the_query_checks_against_everything_installed(self):
        found = {"languages": ["eng", "fra"], "tessdata": {"languages": [{"code": "eng_custom"}]}}
        with patch.object(subtext, "tools", return_value=found):
            answer = json.loads(subtext.query("languages-check", {"text": "eng+eng_custom"}, Host()))
            bad = json.loads(subtext.query("languages-check", {"text": "eng+zzz"}, Host()))
        self.assertEqual((answer["rules"], answer["problems"]), ({"eng": "eng+eng_custom"}, []))
        self.assertEqual(bad["problems"], ["zzz isn't installed."])


class MixedLanguageTests(unittest.TestCase):
    """Tesseract takes one --tessdata-dir, so languages split between Subtext's folder and the system's are linked together."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.data = self.root / "data"
        (self.data / "tesseract" / "tessdata").mkdir(parents=True)
        (self.data / "tesseract" / "tessdata" / "eng_custom.traineddata").write_bytes(b"mine")
        self.system = self.root / "system"
        self.system.mkdir()
        (self.system / "eng.traineddata").write_bytes(b"system")

    def test_the_folder_is_passed_only_when_it_has_every_language(self):
        own = str(self.data / "tesseract" / "tessdata")
        self.assertEqual(subtext.tessdata_for(self.data, "eng_custom"), own)
        self.assertEqual(subtext.tessdata_for(self.data, "eng"), "")
        self.assertEqual(subtext.tessdata_for(self.data, "eng+eng_custom"), "")
        self.assertTrue(subtext.mixed_languages(self.data, "eng+eng_custom"))
        self.assertFalse(subtext.mixed_languages(self.data, "eng_custom"))
        self.assertFalse(subtext.mixed_languages(self.data, "eng+deu"))
        (self.data / "tesseract" / "tessdata" / "eng.traineddata").write_bytes(b"x")
        self.assertEqual(subtext.tessdata_for(self.data, "eng+eng_custom"), own)

    def test_a_mixed_choice_is_linked_into_one_folder(self):
        said = f'List of available languages in "{self.system}" (1):\neng\n'
        with patch.object(subtext.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, said, "")):
            folder = subtext.merge_tessdata(self.data, "eng+eng_custom", "/usr/bin/tesseract", self.root / "merged")
        self.assertEqual(sorted(path.name for path in Path(folder).iterdir()), ["eng.traineddata", "eng_custom.traineddata"])
        self.assertEqual((Path(folder) / "eng.traineddata").read_bytes(), b"system")
        self.assertEqual((Path(folder) / "eng_custom.traineddata").read_bytes(), b"mine")

    def test_a_language_found_nowhere_is_named(self):
        with patch.object(subtext.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, f'List of available languages in "{self.system}" (1):\neng\n', "")):
            with self.assertRaisesRegex(RuntimeError, "language data for deu was not found"):
                subtext.merge_tessdata(self.data, "deu+eng_custom", "/usr/bin/tesseract", self.root / "merged")

    def test_read_track_reads_a_mixed_choice_from_the_merged_folder(self):
        said = f'List of available languages in "{self.system}" (1):\neng\n'
        seen = {}
        video = self.root / "v.mkv"
        video.write_bytes(b"x")
        found = {"ffmpeg": "/f", "ffprobe": "/p", "tesseract": "/usr/bin/tesseract", "languages": ["eng", "eng_custom"], "version": "5.5.0",
                 "seconv": "", "seconvVersion": "", "nocrDatabase": "", "defaultFolder": ""}

        def read_pictures(pictures, tesseract, language, folder, cancelled, progress, workers=1, memory=None, keep=False, tessdata="", details=None):
            seen.update(language=language, tessdata=tessdata, files=sorted(path.name for path in Path(tessdata).iterdir()))
            return [""]
        host = Host(self.data)
        with patch.object(subtext, "tools", return_value=found), patch.object(subtext, "run_cancellable"), \
                patch.object(subtext, "pgs_events", return_value=[{"start": 0, "end": 1, "images": [(0, 0)]}]), \
                patch.object(subtext, "ink_picture", return_value=Picture()), patch.object(subtext, "source_picture", return_value=Picture()), \
                patch.object(subtext, "read_pictures", side_effect=read_pictures), \
                patch.object(subtext.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, said, "")), \
                patch.object(Path, "read_bytes", return_value=b""):
            with self.assertRaisesRegex(RuntimeError, "No text"):
                subtext.read_track({"path": str(video), "index": 1, "kind": "PGS", "language": "eng", "folder": str(self.root / "o"),
                                    "tessLanguages": "eng+eng_custom"}, host)
        self.assertEqual((seen["language"], seen["files"]), ("eng+eng_custom", ["eng.traineddata", "eng_custom.traineddata"]))


class OwnDatabaseTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.data = self.root / "data"
        (self.data / "nocr").mkdir(parents=True)
        (self.data / "nocr" / "Latin.nocr").write_bytes(b"latin")
        (self.data / "nocr" / "installed.json").write_text(json.dumps({"database": "Latin.nocr", "seconvVersion": "5.6.0"}), encoding="utf-8")
        self.cancelled = threading.Event()

    def add(self, *names, content=b"mine"):
        paths = []
        for name in names:
            path = self.root / "mine" / name
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(content)
            paths.append(path)
        return subtext.add_own_databases(self.data, paths, self.cancelled, lambda *args: None)

    def test_a_database_is_copied_listed_as_your_own_and_not_made_the_default(self):
        self.assertEqual(self.add("MyFilm.nocr"), {"databases": ["MyFilm.nocr"]})
        self.assertEqual((self.data / "nocr" / "MyFilm.nocr").read_bytes(), b"mine")
        listed = {entry["name"]: entry for entry in subtext.database_list(self.data)}
        self.assertEqual((listed["MyFilm.nocr"]["own"], listed["Latin.nocr"]["own"]), (True, False))
        self.assertEqual(subtext.installed_database(self.data), str(self.data / "nocr" / "Latin.nocr"))
        self.assertEqual(subtext.install_record(self.data)["seconvVersion"], "5.6.0")

    def test_it_can_be_chosen_as_the_database(self):
        self.add("MyFilm.nocr")
        chosen = str(self.data / "nocr" / "MyFilm.nocr")
        self.assertEqual(subtext.nocr_database(chosen, "", data=self.data), chosen)
        self.assertEqual([(entry["name"], entry["inUse"]) for entry in subtext.database_list(self.data, chosen)], [("Latin.nocr", False), ("MyFilm.nocr", True)])

    def test_the_tools_list_the_databases_and_the_one_in_use(self):
        self.add("MyFilm.nocr")
        chosen = str(self.data / "nocr" / "MyFilm.nocr")

        class Hosted:
            data_folder = self.data
        with patch.object(subtext, "program", return_value=""), patch.object(subtext, "seconv_program", return_value=""):
            found = subtext.tools({"nocrDatabase": chosen}, {}, Hosted())
        self.assertEqual([(entry["name"], entry["own"], entry["inUse"]) for entry in found["databases"]],
                         [("Latin.nocr", False, False), ("MyFilm.nocr", True, True)])

    def test_remove_deletes_only_the_chosen_file_and_forgets_it(self):
        self.add("MyFilm.nocr", "Other.nocr")
        self.assertEqual(subtext.remove_databases(self.data, ["MyFilm.nocr"]), {"removed": ["MyFilm.nocr"]})
        self.assertEqual([entry["name"] for entry in subtext.database_list(self.data)], ["Latin.nocr", "Other.nocr"])
        self.assertEqual(subtext.install_record(self.data)["own"], ["Other.nocr"])
        with self.assertRaisesRegex(subtext.InstallError, "not the name of an nOCR database"):
            subtext.remove_databases(self.data, ["../seconv/seconv"])
        self.assertTrue((self.data / "nocr" / "Latin.nocr").is_file())

    def test_a_download_is_never_replaced_by_accident(self):
        with self.assertRaisesRegex(subtext.InstallError, "already installed from Subtitle Edit"):
            self.add("Latin.nocr")
        self.assertEqual((self.data / "nocr" / "Latin.nocr").read_bytes(), b"latin")
        self.add("Mine.nocr", content=b"one")
        self.add("Mine.nocr", content=b"two")
        self.assertEqual((self.data / "nocr" / "Mine.nocr").read_bytes(), b"two")

    def test_other_files_are_explained(self):
        with self.assertRaisesRegex(subtext.InstallError, "not an nOCR database"):
            self.add("notes.txt")
        with self.assertRaisesRegex(subtext.InstallError, "is empty"):
            self.add("Empty.nocr", content=b"")
        with self.assertRaisesRegex(subtext.InstallError, "not the name of an nOCR database"):
            self.add("bad name.nocr")
        with self.assertRaisesRegex(subtext.InstallError, "No file was chosen"):
            subtext.add_own_databases(self.data, [], self.cancelled, lambda *args: None)

    def test_the_worker_actions_add_and_remove(self):
        host = Host(self.data)
        path = self.root / "Mine.nocr"
        path.write_bytes(b"mine")
        self.assertEqual(json.loads(subtext.action("nocr-install-own", {"files": [str(path)]}, host)), {"databases": ["Mine.nocr"]})
        self.assertEqual(json.loads(subtext.action("nocr-remove-databases", {"names": ["Mine.nocr"]}, host)), {"removed": ["Mine.nocr"]})
        (self.root / "x.txt").write_text("text")
        with self.assertRaisesRegex(RuntimeError, "not an nOCR database"):
            subtext.action("nocr-install-own", {"files": [str(self.root / "x.txt")]}, host)


# The real programs: Tesseract, seconv with a database, and FFmpeg. Run with HYBRID_REAL=1; SECONV and NOCR_DB may name the
# files, or Subtext's own copies in MediaFlo's data folder are used.
REAL = os.environ.get("HYBRID_REAL") == "1"
OWN = Path.home() / ".local" / "share" / "MediaFlo" / "MediaFlo" / "plugin-data" / "subtext" / "nocr"
SECONV = os.environ.get("SECONV") or next((str(path) for path in (OWN / "seconv" / "seconv", Path("/tmp/nocr/seconv")) if path.is_file()), "")
NOCR_DB = os.environ.get("NOCR_DB") or next((str(path) for path in (OWN / "Latin.nocr", Path("/tmp/nocr/Latin.nocr")) if path.is_file()), "")

# Some lines are easy, some are hard on purpose: confusable letters, digits among letters, rare words, and words no dictionary has.
HARD_SRT = """1
00:00:01,000 --> 00:00:03,500
Where are you going?

2
00:00:04,000 --> 00:00:06,000
To the harbor, before dark.
It will be raining soon.

3
00:00:07,000 --> 00:00:09,000
"I don't know," she said.

4
00:00:10,000 --> 00:00:12,000
Illinois rn modern burn l1ll I1l0

5
00:00:13,000 --> 00:00:15,500
The quixotic zeitgeist of Zzyzx, Mr. Kowalczyk?

6
00:00:16,000 --> 00:00:18,000
Ahh... mmm, grrr! Shhh, ugh.

7
00:00:19,000 --> 00:00:21,000
WE ALL FALL DOWN, 5 O'CLOCK!

8
00:00:22,000 --> 00:00:24,000
Tim's 'rnodern' burn (rn=m) vvhere vvas he?

9
00:00:25,000 --> 00:00:27,000
Cl0ud5 0ver the h4rb0r, I1l1
"""

FRENCH_SRT = """1
00:00:01,000 --> 00:00:03,500
Il y a des élèves qui sont arrivés à l'école.

2
00:00:04,000 --> 00:00:06,000
Où est l'hôtel ? Ça coûte cinq euros.

3
00:00:07,000 --> 00:00:09,000
<i>Il était une fois, l'homme</i>

4
00:00:10,000 --> 00:00:12,000
Qu'est-ce que c'est, ce truc ? Quelqu'un l'a vu ?
"""


def build_sample(root, srt_text=HARD_SRT, language="eng"):
    """A Matroska file with one PGS track, drawn by seconv from `srt_text`, as the nOCR tests do."""
    (root / "subs.srt").write_text(srt_text, encoding="utf-8")
    subprocess.run([SECONV, str(root / "subs.srt"), "bluraysup", "--resolution:1920x1080", "--overwrite"], check=True, capture_output=True)
    video = root / "Harbor.mkv"
    subprocess.run(["ffmpeg", "-v", "error", "-copyts", "-f", "lavfi", "-i", "color=black:s=320x180:d=30", "-i", str(root / "subs.sup"),
                    "-map", "0", "-map", "1", "-c:v", "libx264", "-c:s", "copy", "-metadata:s:s:0", f"language={language}", str(video)], check=True)
    return video


@unittest.skipUnless(REAL and SECONV and NOCR_DB and shutil.which("tesseract") and shutil.which("ffmpeg") and shutil.which("ffprobe"),
                     "Set HYBRID_REAL=1 (with tesseract, ffmpeg and seconv with a database available) to run with the real programs")
class RealHybridTests(unittest.TestCase):
    """End to end: seconv draws a PGS track, FFmpeg muxes it, and Subtext reads it in each engine mode with the real Tesseract
    and seconv."""

    @classmethod
    def setUpClass(cls):
        try:
            from PySide6.QtWidgets import QApplication
        except ImportError as error:
            raise unittest.SkipTest(str(error))
        # A QApplication, not a QGuiApplication: the window tests that follow in the same run need one for their dialogs.
        QApplication.instance() or QApplication([])
        cls.folder = tempfile.TemporaryDirectory()
        cls.root = Path(cls.folder.name)
        cls.video = build_sample(cls.root)

    @classmethod
    def tearDownClass(cls):
        cls.folder.cleanup()

    def read(self, engine, data, **extra):
        host = Host(data)
        tracks = json.loads(subtext.action("scan", {"paths": [str(self.video)]}, host))[0]["tracks"]
        options = {"path": str(self.video), **tracks[0], "ocrEngine": engine, "seconv": SECONV, "nocrDatabase": NOCR_DB,
                   "folder": str(self.root / f"out-{engine}-{extra.get('name', '')}"), "keepPictures": False, "overwrite": True, **extra}
        return json.loads(subtext.action("read", options, host)), host

    def test_both_mode_reads_the_track_checks_doubtful_lines_and_writes_the_review_files(self):
        data = self.root / "data"
        result, host = self.read("both", data)
        cues = subtext.parse_srt(Path(result["srt"]).read_text(encoding="utf-8"))
        texts = [cue[2] for cue in cues]
        print("\nBoth mode:", result["summary"])
        for number, text in enumerate(texts, 1):
            print(f"  {number}: {text!r}")
        self.assertEqual(len(cues), 9)
        self.assertEqual([round(cue[0]) for cue in cues], [1, 4, 7, 10, 13, 16, 19, 22, 25])
        # The easy lines are read right.
        self.assertEqual(texts[0], "Where are you going?")
        self.assertEqual(texts[1], "To the harbor, before dark.\nIt will be raining soon.")
        self.assertEqual(texts[2], "\"I don't know,\" she said.")
        # The summary says what happened, with numbers that agree with the review file.
        content = subtext.read_sidecar(host, result["srt"])
        summary = content["summary"]
        self.assertRegex(result["summary"], r"^Read 9 lines: \d+ by Tesseract, \d+ checked with nOCR \(\d+ changed\)\. (No lines|1 line|\d+ lines) still doubtful\.$")
        self.assertEqual((summary["lines"], summary["checked"], summary["changed"], summary["doubtful"]),
                         (9, result["checked"], result["changed"], result["doubtful"]))
        self.assertGreater(summary["checked"], 0, "the hard lines should have needed nOCR's second look")
        # "vvhere vvas" is what Tesseract reads, and "where was" what nOCR matches, which the dictionary prefers.
        self.assertGreaterEqual(summary["changed"], 1, "nOCR should have won at least one doubtful line")
        self.assertTrue(any(cue["engine"] == "nocr" and cue["alt"] and cue["alt"]["engine"] == "tesseract" for cue in content["cues"]))
        self.assertEqual(sum(1 for cue in content["cues"] if cue["doubtful"]), result["doubtful"])
        self.assertEqual(sum(1 for cue in content["cues"] if cue["changed"]), result["changed"])
        for cue in content["cues"]:
            self.assertIn(cue["engine"], ("tesseract", "nocr"))
            if cue["checked"] and cue["alt"]:
                self.assertNotEqual(cue["alt"]["text"], cue["text"])
        # Pictures are kept for the doubtful lines only, though keep pictures is off, and the sidecar is not beside the video.
        if result["doubtful"]:
            self.assertEqual(result["pictures"], "")
            kept = json.loads(Path(result["reviewPictures"]).read_text(encoding="utf-8"))["cues"]
            self.assertEqual([cue["number"] for cue in kept], [cue["number"] for cue in content["cues"] if cue["doubtful"]])
        self.assertEqual(sorted(path.suffix for path in self.root.glob("*.json")), [])

    def test_a_review_is_saved_into_the_real_srt(self):
        data = self.root / "data-review"
        result, host = self.read("both", data, name="review")
        before = Path(result["srt"]).read_text(encoding="utf-8")
        state = subtext.review_state(host, result["srt"])
        self.assertEqual(len(state["doubtful"]), result["doubtful"])
        if not state["doubtful"]:
            self.skipTest("nothing was left doubtful to review")
        first = state["doubtful"][0]
        answer = subtext.apply_review(host, result["srt"], {first["number"]: "Reviewed by hand"}, [cue["number"] for cue in state["doubtful"][1:]])
        after = Path(result["srt"]).read_text(encoding="utf-8")
        self.assertEqual((answer["saved"], answer["remaining"]), (1, 0))
        self.assertEqual(len(subtext.parse_srt(after)), len(subtext.parse_srt(before)))
        changed = [(a, b) for a, b in zip(subtext.parse_srt(before), subtext.parse_srt(after)) if a != b]
        self.assertEqual([b[2] for _a, b in changed], ["Reviewed by hand"])
        self.assertEqual([(a[0], a[1]) for a, _b in changed], [(b[0], b[1]) for _a, b in changed])

    def test_a_french_track_is_read_with_french_data_and_the_french_dictionary(self):
        if "fra" not in subprocess.run(["tesseract", "--list-langs"], capture_output=True, text=True).stdout.split():
            self.skipTest("no French language data for Tesseract")
        folder = self.root / "french"
        folder.mkdir()
        video = build_sample(folder, FRENCH_SRT, "fre")
        host = Host(self.root / "data-fr")
        tracks = json.loads(subtext.action("scan", {"paths": [str(video)]}, host))[0]["tracks"]
        result = json.loads(subtext.action("read", {"path": str(video), **tracks[0], "ocrEngine": "both", "seconv": SECONV, "nocrDatabase": NOCR_DB,
                                                    "folder": str(folder / "out"), "keepPictures": False}, host))
        texts = [cue[2] for cue in subtext.parse_srt(Path(result["srt"]).read_text(encoding="utf-8"))]
        print("\nFrench, both:", result["summary"])
        for number, text in enumerate(texts, 1):
            print(f"  {number}: {text!r}")
        self.assertEqual(result["language"], "fra")
        self.assertEqual(len(texts), 4)
        self.assertIn("é", texts[0])
        self.assertTrue(texts[2].lstrip("<i>").lower().startswith("il était une fois"))
        self.assertRegex(result["summary"], r"^Read 4 lines")
        if subtext.spell_available():
            self.assertEqual(subtext.read_sidecar(host, result["srt"])["language"], "fra")

    def test_tesseract_alone_gives_the_same_text_with_scores(self):
        data = self.root / "data-tess"
        both, _ = self.read("both", data, name="a")
        tess, host = self.read("tesseract", data, name="b")
        print("\nTesseract mode:", tess["summary"])
        self.assertTrue(tess["summary"].startswith("Read 9 lines with Tesseract."))
        self.assertEqual(tess["checked"], 0)
        content = subtext.read_sidecar(host, tess["srt"])
        self.assertTrue(all(cue["engine"] == "tesseract" for cue in content["cues"]))
        self.assertTrue(all(cue["min"] is not None for cue in content["cues"]))
        # Where nOCR changed nothing, the two files are the same.
        both_cues = subtext.parse_srt(Path(both["srt"]).read_text(encoding="utf-8"))
        tess_cues = subtext.parse_srt(Path(tess["srt"]).read_text(encoding="utf-8"))
        self.assertEqual([(cue[0], cue[1]) for cue in both_cues], [(cue[0], cue[1]) for cue in tess_cues])
        if both["changed"] == 0:
            self.assertEqual(both_cues, tess_cues)

    def test_tsv_text_is_the_same_as_the_plain_text_on_real_pictures(self):
        from PySide6.QtGui import QColor, QFont, QImage, QPainter
        pictures = []
        for text in ("Where are you going?", "To the harbor, before dark.", "Illinois rn modern burn", "WE ALL FALL DOWN, 5 O'CLOCK!"):
            image = QImage(900, 90, QImage.Format.Format_RGB32)
            image.fill(QColor("white"))
            painter = QPainter(image)
            painter.setPen(QColor("black"))
            painter.setFont(QFont("DejaVu Sans", 28))
            painter.drawText(20, 60, text)
            painter.end()
            pictures.append(image)
        with tempfile.TemporaryDirectory() as folder:
            plain = subtext.read_pictures(pictures, shutil.which("tesseract"), "eng", folder, threading.Event(), lambda done: None)
            details = [None] * len(pictures)
            scored = subtext.read_pictures(pictures, shutil.which("tesseract"), "eng", folder, threading.Event(), lambda done: None, details=details)
        self.assertEqual(plain, scored)
        for text, words in zip(scored, details):
            self.assertEqual(" ".join(word for word, _ in words).split(), text.split())
            self.assertTrue(all(0 <= confidence <= 100 for _word, confidence in words))


try:
    from PySide6.QtCore import QSettings, Qt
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
class WindowTests(unittest.TestCase):
    """The settings and the review panel in MediaFlo's plugin window, with the worker answering for real."""

    def setUp(self):
        QApplication.instance() or QApplication([])
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        state_root = patch("mediaflo.appsettings.state_root", return_value=self.root / "state")
        state_root.start()
        self.addCleanup(state_root.stop)
        self.data = self.root / "state" / "plugin-data" / "subtext"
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

    def evaluate(self, expression):
        value = QQmlExpression(QQmlEngine.contextForObject(self.qml), self.qml, expression).evaluate()[0]
        return value.toVariant() if hasattr(value, "toVariant") else value

    def item(self, name):
        return next(item for item in walk(self.top) if item.objectName() == name)

    def shown(self, name):
        item = next((item for item in walk(self.top) if item.objectName() == name), None)
        return item is not None and bool(item.isVisible())

    def test_both_is_a_third_engine_that_shows_both_sets_of_settings(self):
        self.evaluate("root.showSettings = true")
        self.evaluate("root.saveSetting('ocrEngine', 'both')")
        QTest.qWait(80)
        self.assertEqual(self.evaluate("root.ocrEngine"), "both")
        options = [option["text"] for option in self.item("ocrEngine").property("model")]
        self.assertEqual(options, ["Tesseract (default)", "nOCR (Subtitle Edit)", "Both (Tesseract, then nOCR for doubtful lines)"])
        for name in ("tesseractInstall", "nocrInstall", "tesseractPath", "seconvPath", "ownTesseract", "ownNocr"):
            self.assertTrue(self.shown(name), name)
        self.assertFalse(self.shown("nocrLanguageNote"))
        self.assertTrue(self.item("fallbackLanguage").property("enabled"))
        # Reading needs Tesseract only; nOCR is a bonus.
        self.evaluate("root.toolInfo = ({ ffmpeg: '', ffprobe: '', tesseract: '/t', languages: [], seconv: '', seconvVersion: '', nocrDatabase: '' })")
        self.assertTrue(self.evaluate("root.engineReady"))
        self.assertFalse(self.evaluate("root.nocrReady"))
        self.evaluate("root.toolInfo = ({ ffmpeg: '', ffprobe: '', tesseract: '', languages: [], seconv: '/s', seconvVersion: '5.6.0', nocrDatabase: '/d' })")
        self.assertFalse(self.evaluate("root.engineReady"))

    def test_tesseract_stays_the_default_and_hides_the_nocr_half_of_the_own_files(self):
        self.evaluate("root.showSettings = true")
        QTest.qWait(60)
        self.assertEqual(self.evaluate("root.ocrEngine"), "tesseract")
        self.assertTrue(self.shown("ownTesseract"))
        self.assertFalse(self.shown("ownNocr"))
        self.assertTrue(self.shown("ownLanguageAdd"))
        self.evaluate("root.saveSetting('ocrEngine', 'nocr')")
        QTest.qWait(60)
        self.assertFalse(self.shown("ownTesseract"))
        self.assertTrue(self.shown("ownDatabaseAdd"))

    def test_the_own_training_card_explains_where_each_kind_is_trained(self):
        self.evaluate("root.showSettings = true")
        QTest.qWait(60)
        help_text = self.item("ownTrainingHelp").property("text")
        self.assertIn("Subtitle Edit", help_text)
        self.assertIn("TrainingTesseract-5.html", help_text)
        self.assertIn("as they are", help_text)

    def test_own_languages_and_databases_are_listed_with_remove_and_use(self):
        self.evaluate("root.saveSetting('ocrEngine', 'both')")
        self.evaluate("root.showSettings = true")
        self.evaluate("root.toolInfo = ({ ffmpeg: '', ffprobe: '', tesseract: '/t', languages: ['eng'], seconv: '/s', seconvVersion: '5.6.0', nocrDatabase: '/n/Latin.nocr',"
                      " tessdata: { folder: '/tess', quality: 'fast', languages: [{ code: 'eng', name: 'English', size: 1000000, own: false }, { code: 'eng_custom', name: 'eng_custom', size: 2000000, own: true }] },"
                      " databases: [{ name: 'Latin.nocr', path: '/n/Latin.nocr', own: false, inUse: true }, { name: 'Mine.nocr', path: '/n/Mine.nocr', own: true, inUse: false }] })")
        QTest.qWait(80)
        self.assertTrue(self.shown("ownLanguage_eng_custom"))
        self.assertFalse(self.shown("ownLanguage_eng"))
        self.assertTrue(self.shown("database_Latin.nocr"))
        self.assertTrue(self.shown("database_Mine.nocr"))
        self.evaluate("root.saveSetting('nocrDatabase', '/n/Mine.nocr')")
        self.assertEqual(self.dialog.state["pluginSettings"]["nocrDatabase"], "/n/Mine.nocr")

    def test_the_languages_setting_is_validated_before_it_is_kept(self):
        self.evaluate("root.saveSetting('advancedReading', true)")
        self.evaluate("root.showSettings = true")
        QTest.qWait(60)
        self.assertFalse(self.evaluate("root.setTessLanguages('eng+definitely_not_installed')"))
        self.assertIn("definitely_not_installed isn't installed", self.evaluate("root.tessLanguagesNote.text"))
        self.assertEqual(self.evaluate("root.saved.tessLanguages || ''"), "")

    def test_the_review_panel_loads_edits_accepts_and_saves(self):
        srt = self.root / "Harbor.en.srt"
        srt.write_text(ReviewTests.SRT, encoding="utf-8")
        host = Host(self.data)
        records = [{"number": number, "start": start, "end": end, "text": text, "engine": "tesseract", "mean": 55.0, "min": 40.0, "unknown": ["wrold"] if number == 4 else [],
                    "doubtful": number > 1, "checked": False, "changed": False, "alt": {"engine": "nocr", "text": "Hello world"} if number == 4 else None,
                    "reviewed": "", "pictures": []}
                   for number, (start, end, text) in enumerate([(1, 3, "Where are you"), (4, 6, "Where ore you\nline two"), (7, 9, "<i>he is hexe</i>"), (10, 12, "Hello wrold")], 1)]
        subtext.write_sidecar(host, srt, {"version": 1, "srt": str(srt), "video": "", "language": "eng", "engine": "both", "pictures": "",
                                          "summary": subtext.make_summary(records, "both"), "cues": records})
        self.evaluate("root.setResult('/v/Harbor.mkv', 3, { state: 'done', srt: '%s', pictures: '', reviewPictures: '', doubtful: 3, summary: 'Read 4 lines.', text: '4 lines' })" % srt)
        QTest.qWait(60)
        self.assertEqual(self.evaluate("root.doubtfulTotal"), 3)
        self.evaluate("root.openReview('')")
        QTest.qWait(120)
        self.assertTrue(self.shown("subtextReviewView"))
        self.assertEqual(self.evaluate("reviewPanel.cues.length"), 3)
        self.assertEqual(self.item("reviewText").property("text"), "Where ore you\nline two")
        self.assertEqual(self.item("reviewTime").property("text"), "00:00:04,000 → 00:00:06,000")
        # Enter accepts the line as it is and goes on to the next.
        QTest.keyClick(self.dialog.view, Qt.Key.Key_Return)
        QTest.qWait(40)
        self.assertEqual(self.evaluate("reviewPanel.current"), 1)
        self.assertEqual(self.evaluate("reviewPanel.statusOf(2)"), "accepted")
        # Shift+Enter adds a line break instead.
        QTest.keyClick(self.dialog.view, Qt.Key.Key_Return, Qt.KeyboardModifier.ShiftModifier)
        QTest.qWait(40)
        self.assertEqual(self.evaluate("reviewPanel.current"), 1)
        self.assertEqual(self.item("reviewText").property("text"), "<i>he is hexe</i>\n")
        # Ctrl+arrows move between lines without deciding.
        QTest.keyClick(self.dialog.view, Qt.Key.Key_Right, Qt.KeyboardModifier.ControlModifier)
        QTest.qWait(40)
        self.assertEqual(self.evaluate("reviewPanel.current"), 2)
        # The other engine's reading is used with a click.
        self.assertTrue(self.shown("reviewAlternative"))
        self.evaluate("reviewPanel.useAlternative()")
        self.assertEqual(self.item("reviewText").property("text"), "Hello world")
        self.assertEqual(self.evaluate("reviewPanel.statusOf(4)"), "edited")
        self.evaluate("reviewPanel.accept()")
        self.assertEqual(self.evaluate("reviewPanel.decided"), 3)
        self.assertTrue(self.evaluate("reviewPanel.save()"))
        QTest.qWait(60)
        text = srt.read_text(encoding="utf-8")
        self.assertIn("Hello world", text)
        self.assertIn("<i>he is hexe</i>\n\n", text)
        self.assertEqual(self.evaluate("root.results['/v/Harbor.mkv|3'].doubtful"), 0)
        self.assertFalse(self.shown("reviewList"))
        self.assertTrue(self.shown("reviewEmpty"))
        self.assertEqual(self.evaluate("root.doubtfulTotal"), 0)

    def test_mark_as_fine_and_leaving_with_unsaved_changes(self):
        srt = self.root / "Harbor.en.srt"
        srt.write_text(ReviewTests.SRT, encoding="utf-8")
        host = Host(self.data)
        records = [{"number": number, "start": start, "end": end, "text": text, "engine": "tesseract", "mean": 55.0, "min": 40.0, "unknown": [],
                    "doubtful": True, "checked": False, "changed": False, "alt": None, "reviewed": "", "pictures": []}
                   for number, (start, end, text) in enumerate([(1, 3, "Where are you"), (4, 6, "Where ore you\nline two")], 1)]
        subtext.write_sidecar(host, srt, {"version": 1, "srt": str(srt), "video": "", "language": "eng", "engine": "tesseract", "pictures": "",
                                          "summary": subtext.make_summary(records, "tesseract"), "cues": records})
        self.evaluate("root.setResult('/v/Harbor.mkv', 3, { state: 'done', srt: '%s', pictures: '', reviewPictures: '', doubtful: 2, summary: 'Read.', text: '2 lines' })" % srt)
        self.evaluate("root.openReview('%s')" % srt)
        QTest.qWait(120)
        self.evaluate("reviewPanel.markFine()")
        self.assertEqual(self.evaluate("reviewPanel.statusOf(1)"), "fine")
        self.evaluate("reviewPanel.back()")
        self.assertTrue(self.shown("reviewLeaving"))
        self.evaluate("reviewPanel.leaving = false")
        self.evaluate("reviewPanel.back()")
        self.evaluate("reviewPanel.closed()")
        QTest.qWait(40)
        self.assertFalse(self.evaluate("root.reviewing"))
        # Nothing was saved: the file and the doubtful count are as they were.
        self.assertEqual(srt.read_text(encoding="utf-8"), ReviewTests.SRT)
        self.assertEqual(self.evaluate("root.doubtfulTotal"), 2)


if __name__ == "__main__":
    unittest.main()
