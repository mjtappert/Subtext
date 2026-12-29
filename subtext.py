"""Subtext's worker: reads picture subtitles (Blu-ray PGS and DVD VobSub) from videos and writes them as SRT text.

MediaFlo runs action() on a worker thread and query() on the main thread. Pictures come out of the video with FFmpeg,
are decoded here, turned into dark text on white with Qt, and read by Tesseract in batches. Or, with the nOCR engine,
the track is handed to Subtitle Edit's command-line converter (seconv), which reads it with its own pattern matching."""
import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
from collections import Counter
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from pathlib import Path

PICTURE_CODECS = {"hdmv_pgs_subtitle": "PGS", "dvd_subtitle": "DVD"}
BATCH = 40
PICTURES_KEPT = 40  # How many tracks' pictures are kept for review, newest first.
HIDDEN = {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}

# ISO 639-2 codes as videos name them, to the ISO 639-1 codes subtitle file names use and Tesseract's language names.
LANGUAGES = {
    "eng": ("en", "eng"), "fre": ("fr", "fra"), "fra": ("fr", "fra"), "ger": ("de", "deu"), "deu": ("de", "deu"),
    "spa": ("es", "spa"), "ita": ("it", "ita"), "por": ("pt", "por"), "dut": ("nl", "nld"), "nld": ("nl", "nld"),
    "swe": ("sv", "swe"), "nor": ("no", "nor"), "dan": ("da", "dan"), "fin": ("fi", "fin"), "pol": ("pl", "pol"),
    "cze": ("cs", "ces"), "ces": ("cs", "ces"), "hun": ("hu", "hun"), "gre": ("el", "ell"), "ell": ("el", "ell"),
    "tur": ("tr", "tur"), "rus": ("ru", "rus"), "ukr": ("uk", "ukr"), "jpn": ("ja", "jpn"), "kor": ("ko", "kor"),
    "chi": ("zh", "chi_sim"), "zho": ("zh", "chi_sim"), "ara": ("ar", "ara"), "heb": ("he", "heb"),
    "hin": ("hi", "hin"), "tha": ("th", "tha"), "vie": ("vi", "vie"), "ind": ("id", "ind"), "rum": ("ro", "ron"),
    "ron": ("ro", "ron"), "hrv": ("hr", "hrv"), "srp": ("sr", "srp"), "slo": ("sk", "slk"), "slk": ("sk", "slk"),
    "bul": ("bg", "bul"), "cat": ("ca", "cat"), "ice": ("is", "isl"), "isl": ("is", "isl"),
}


class Cancelled(Exception):
    pass


# Finding the programs.

def program(name, chosen="", folders=None):
    """The path of `name` (ffmpeg, ffprobe, tesseract, seconv): the one chosen in Subtext's settings, else one on PATH
    or in the usual install folders (`folders` where given), else ""."""
    if chosen and Path(chosen).is_file():
        return str(chosen)
    found = shutil.which(name)
    if found:
        return found
    if folders is None:
        folders = ["/opt/homebrew/bin", "/usr/local/bin"]
        if sys.platform == "win32":
            folders = [os.path.expandvars(r"%ProgramFiles%\Tesseract-OCR"),
                       os.path.expandvars(r"%LocalAppData%\Programs\Tesseract-OCR")]
    for folder in folders:
        for candidate in (Path(folder) / name, Path(folder) / f"{name}.exe"):
            if candidate.is_file():
                return str(candidate)
    return ""


# Subtitle Edit's seconv and its nOCR databases.

def seconv_folders(platform=None, env=None, home=None):
    """The folders Subtitle Edit's seconv is usually installed in, for `platform` (sys.platform)."""
    platform, env, home = platform or sys.platform, os.environ if env is None else env, Path(home or Path.home())
    if platform == "win32":
        found = [env.get("ProgramFiles"), env.get("ProgramFiles(x86)"), env.get("ProgramW6432")]
        found = [Path(base) / "Subtitle Edit" for base in found if base]
        if env.get("LocalAppData"):
            found.append(Path(env["LocalAppData"]) / "Programs" / "Subtitle Edit")
        return [str(folder) for folder in found]
    if platform == "darwin":
        return ["/Applications/Subtitle Edit.app/Contents/MacOS", str(home / "Applications" / "Subtitle Edit.app" / "Contents" / "MacOS"),
                "/opt/homebrew/bin", "/usr/local/bin", str(home / ".local" / "bin")]
    return [str(home / ".local" / "bin"), "/opt/subtitleedit", "/opt/SubtitleEdit", "/opt/subtitle-edit",
            str(home / "SubtitleEdit"), "/usr/local/bin", "/usr/bin"]


def seconv_program(chosen=""):
    """The seconv program: the one chosen in Subtext's settings, else one on PATH or where Subtitle Edit installs it,
    else ""."""
    return program("seconv", chosen, seconv_folders())


def nocr_folders(seconv="", platform=None, env=None, home=None):
    """The folders Subtitle Edit keeps its nOCR databases in, most likely first, for `platform`. Case matters on
    Linux, and Subtitle Edit has named the folder both Ocr and OCR."""
    platform, env, home = platform or sys.platform, os.environ if env is None else env, Path(home or Path.home())
    if platform == "win32":
        bases = [Path(env["AppData"]) / "Subtitle Edit"] if env.get("AppData") else []
    elif platform == "darwin":
        bases = [home / "Library" / "Application Support" / "Subtitle Edit", home / ".config" / "Subtitle Edit"]
    else:
        config = Path(env["XDG_CONFIG_HOME"]) if env.get("XDG_CONFIG_HOME") else home / ".config"
        bases = [config / "Subtitle Edit", home / ".config" / "Subtitle Edit"]
    if seconv:
        # A copy of Subtitle Edit that keeps its data beside itself.
        bases.append(Path(seconv).parent)
    folders = []
    for base in bases:
        for name in ("Ocr", "OCR"):
            if base / name not in folders:
                folders.append(base / name)
    return [str(folder) for folder in folders]


def nocr_database(chosen="", seconv="", platform=None, env=None, home=None):
    """The nOCR database to read with: the one chosen in Subtext's settings, else Latin.nocr in Subtitle Edit's data
    folder, else ""."""
    if chosen and Path(chosen).expanduser().is_file():
        return str(Path(chosen).expanduser())
    if chosen:
        return ""
    for folder in nocr_folders(seconv, platform, env, home):
        if (Path(folder) / "Latin.nocr").is_file():
            return str(Path(folder) / "Latin.nocr")
    return ""


def seconv_version(seconv):
    """seconv's version, such as "5.5.0", or "". Version 5.5.0 prints nothing for --version when its output isn't a
    terminal, so its --help-json, which names its version, is the second try."""
    for arguments in (["--version"], ["--help-json"]):
        try:
            said = subprocess.run([seconv, *arguments], capture_output=True, text=True, timeout=20, **HIDDEN).stdout
            if arguments[0] == "--help-json":
                said = str(json.loads(said).get("version", ""))
        except (OSError, subprocess.SubprocessError, ValueError, AttributeError):
            continue
        found = re.search(r"\d+(?:\.\d+)+", said)
        if found:
            return found.group(0)
    return ""


def tools(options, memory, host=None):
    """{"ffmpeg", "ffprobe", "tesseract", "seconv": paths or "", "version": Tesseract's version or "", "languages": its
    installed languages, "seconvVersion", "nocrDatabase": the nOCR database that would be read with or ""}. These are
    kept in `memory` until the chosen Tesseract or seconv changes, as asking for them takes a moment."""
    tesseract = program("tesseract", options.get("tesseract", ""))
    key = ("tesseract", tesseract)
    if key not in memory:
        languages, version = [], ""
        if tesseract:
            try:
                listed = subprocess.run([tesseract, "--list-langs"], capture_output=True, text=True, timeout=10, **HIDDEN)
                languages = sorted(line.strip() for line in listed.stdout.splitlines()[1:]
                                   if line.strip() and line.strip() != "osd")
                said = subprocess.run([tesseract, "--version"], capture_output=True, text=True, timeout=10, **HIDDEN)
                found = re.search(r"tesseract\s+v?(\d+(?:\.\d+)+)", said.stdout + said.stderr, re.IGNORECASE)
                version = found.group(1) if found else ""
            except (OSError, subprocess.SubprocessError):
                pass
        memory[key] = {"languages": languages, "version": version}
    seconv = seconv_program(options.get("seconv", ""))
    key = ("seconv", seconv)
    if key not in memory:
        memory[key] = seconv_version(seconv) if seconv else ""
    # MediaFlo 1.14.7+ shares the FFmpeg it uses, which may be its own copy rather than one on PATH.
    shared = getattr(host, "tool", None)
    return {"ffmpeg": program("ffmpeg", options.get("ffmpeg") or (shared("ffmpeg") if shared else "")),
            "ffprobe": program("ffprobe", options.get("ffprobe") or (shared("ffprobe") if shared else "")),
            "tesseract": tesseract, "defaultFolder": default_folder(), **memory[("tesseract", tesseract)],
            "seconv": seconv, "seconvVersion": memory[("seconv", seconv)],
            "nocrDatabase": nocr_database(options.get("nocrDatabase", ""), seconv)}


# Finding the picture subtitles in a video.

CAPTION_TITLE = re.compile(r"\b(sdh|cc|closed[ -]?captions?|hearing[ -]impaired)\b", re.IGNORECASE)
FORCED_TITLE = re.compile(r"\bforced\b", re.IGNORECASE)


def track_flags(disposition, title):
    """(captions, forced) for a track: CC or SDH, and forced, from its disposition or its title."""
    disposition = disposition or {}
    return (bool(disposition.get("hearing_impaired")) or bool(CAPTION_TITLE.search(title or "")),
            bool(disposition.get("forced")) or bool(FORCED_TITLE.search(title or "")))


def picture_tracks(path, ffprobe):
    """The video's picture subtitle tracks: [{"index", "kind" (PGS or DVD), "language", "title", "captions", "forced",
    "count"}]."""
    if not ffprobe:
        raise RuntimeError("FFprobe was not found. Install FFmpeg, or choose ffprobe in Subtext's settings.")
    found = subprocess.run([ffprobe, "-v", "error", "-select_streams", "s", "-show_streams", "-of", "json", str(path)],
                           capture_output=True, text=True, timeout=60, **HIDDEN)
    if found.returncode != 0:
        raise RuntimeError((found.stderr.strip().splitlines() or ["FFprobe could not read the video."])[-1])
    tracks = []
    for stream in json.loads(found.stdout or "{}").get("streams", []):
        kind = PICTURE_CODECS.get(stream.get("codec_name", ""))
        if not kind:
            continue
        tags = {key.lower(): value for key, value in (stream.get("tags") or {}).items()}
        count = next((tags[key] for key in tags if key.startswith("number_of_frames")), "")
        captions, forced = track_flags(stream.get("disposition"), tags.get("title", ""))
        tracks.append({"index": int(stream["index"]), "kind": kind, "language": tags.get("language", "und"),
                       "title": tags.get("title", ""), "captions": captions, "forced": forced,
                       "count": int(count) if str(count).isdigit() else 0})
    return tracks


# Blu-ray PGS.

def ycrcb_rgb(y, cr, cb):
    y -= 16

    def clamp(value):
        return max(0, min(255, int(round(value))))

    return (clamp(1.164 * y + 1.793 * (cr - 128)), clamp(1.164 * y - 0.213 * (cb - 128) - 0.533 * (cr - 128)),
            clamp(1.164 * y + 2.112 * (cb - 128)))


def pgs_rle(data, width, height):
    """PGS run-length data as one palette index per pixel, row by row."""
    out = bytearray()
    position, end = 0, len(data)
    while position < end:
        value = data[position]
        position += 1
        if value:
            out.append(value)
            continue
        flags = data[position] if position < end else 0
        position += 1
        if flags == 0:
            column = len(out) % width if width else 0
            if column:
                out.extend(bytes(width - column))
            continue
        if flags & 0x40:
            run = ((flags & 0x3F) << 8) | data[position]
            position += 1
        else:
            run = flags & 0x3F
        colour = 0
        if flags & 0x80:
            colour = data[position]
            position += 1
        out.extend(bytes((colour,)) * run)
    size = width * height
    return bytes(out[:size]) + bytes(max(0, size - len(out)))


def pgs_events(data):
    """The subtitles in a PGS (.sup) stream, as [{"start", "end" (seconds, or None for the last), "images":
    [(x, y, width, height, (kind, pixels), palette)]}], where palette maps an index to (r, g, b, alpha)."""
    palettes, objects, partial = {}, {}, {}
    events, pending, showing = [], None, None
    position = 0
    while position + 13 <= len(data):
        if data[position:position + 2] != b"PG":
            raise ValueError("The subtitles are not valid PGS.")
        pts = struct.unpack(">I", data[position + 2:position + 6])[0] / 90000
        kind = data[position + 10]
        size = struct.unpack(">H", data[position + 11:position + 13])[0]
        body = data[position + 13:position + 13 + size]
        position += 13 + size
        if kind == 0x16:
            pending = {"time": pts, "palette": body[9], "objects": []}
            if body[7] & 0xC0:
                objects.clear()
            cursor = 11
            for _ in range(body[10]):
                identifier, flags = struct.unpack(">H", body[cursor:cursor + 2])[0], body[cursor + 3]
                x, y = struct.unpack(">HH", body[cursor + 4:cursor + 8])
                pending["objects"].append((identifier, x, y))
                cursor += 16 if flags & 0x80 else 8
        elif kind == 0x14:
            palette = palettes.setdefault(body[0], {})
            for cursor in range(2, len(body) - 4, 5):
                index, y, cr, cb, alpha = body[cursor:cursor + 5]
                palette[index] = (*ycrcb_rgb(y, cr, cb), alpha)
        elif kind == 0x15:
            identifier, sequence = struct.unpack(">H", body[0:2])[0], body[3]
            if sequence & 0x80:
                width, height = struct.unpack(">HH", body[7:11])
                partial[identifier] = [width, height, bytearray(body[11:])]
            elif identifier in partial:
                partial[identifier][2].extend(body[4:])
            if sequence & 0x40 and identifier in partial:
                width, height, rle = partial.pop(identifier)
                objects[identifier] = (width, height, bytes(rle))
        elif kind == 0x80 and pending is not None:
            if showing is not None:
                showing["end"] = pending["time"]
                showing = None
            palette = dict(palettes.get(pending["palette"], {}))
            images = [(x, y, *objects[identifier][:2], ("pgs", objects[identifier][2]), palette)
                      for identifier, x, y in pending["objects"] if identifier in objects]
            if images:
                showing = {"start": pending["time"], "end": None, "images": images}
                events.append(showing)
            pending = None
    return events


# DVD VobSub.

def hexdump_bytes(text):
    """The bytes in FFprobe's -show_data hexdump."""
    out = bytearray()
    for line in (text or "").splitlines():
        if ":" not in line:
            continue
        hexadecimal = line.split(":", 1)[1].strip().split("  ")[0]
        out.extend(bytes.fromhex(hexadecimal.replace(" ", "")))
    return bytes(out)


def dvd_palette(extradata):
    """The 16 RGB colours in a VobSub track's codec data, or None."""
    found = re.search(rb"palette:\s*([0-9a-fA-F, ]+)", extradata or b"")
    if not found:
        return None
    colours = [int(value, 16) for value in found.group(1).decode().replace(" ", "").split(",") if value][:16]
    return [((value >> 16) & 255, (value >> 8) & 255, value & 255) for value in colours] if len(colours) == 16 else None


def dvd_rle(data, offset, width, rows):
    """One field of DVD subtitle run-length data, 2 bits a pixel, as rows of values 0–3."""
    lines, nibble, end = [], offset * 2, len(data) * 2

    def read():
        nonlocal nibble
        if nibble >= end:
            return 0
        value = data[nibble // 2]
        value = value >> 4 if nibble % 2 == 0 else value & 15
        nibble += 1
        return value

    for _ in range(rows):
        line = bytearray()
        while len(line) < width and nibble < end:
            value = read()
            for limit in (0x4, 0x10, 0x40):
                if value >= limit:
                    break
                value = (value << 4) | read()
            run, colour = value >> 2, value & 3
            line.extend(bytes((colour,)) * (width - len(line) if run == 0 else min(run, width - len(line))))
        nibble += nibble % 2
        lines.append(bytes(line.ljust(width, b"\0")))
    return lines


def dvd_event(packet, start, colours):
    """One DVD subtitle packet as an event like pgs_events() gives, or None when it shows nothing."""
    if len(packet) < 4:
        return None
    control = struct.unpack(">H", packet[2:4])[0]
    slots, alpha, area, fields, shown, hidden = (3, 2, 1, 0), (15, 15, 15, 0), None, None, 0.0, None
    seen = set()
    while control + 4 <= len(packet) and control not in seen:
        seen.add(control)
        delay, following = struct.unpack(">HH", packet[control:control + 4])
        when = delay * 1024 / 90000
        cursor = control + 4
        while cursor < len(packet):
            command = packet[cursor]
            cursor += 1
            if command == 0xFF:
                break
            if command in (0x00, 0x01):
                shown = when
            elif command == 0x02 and delay != 0xFFFF:
                hidden = when
            elif command in (0x03, 0x04):
                values = (packet[cursor] >> 4, packet[cursor] & 15, packet[cursor + 1] >> 4, packet[cursor + 1] & 15)
                slots, alpha = (values, alpha) if command == 0x03 else (slots, values)
                cursor += 2
            elif command == 0x05:
                values = packet[cursor:cursor + 6]
                x1, x2 = (values[0] << 4) | (values[1] >> 4), ((values[1] & 15) << 8) | values[2]
                y1, y2 = (values[3] << 4) | (values[4] >> 4), ((values[4] & 15) << 8) | values[5]
                area = (x1, y1, x2 - x1 + 1, y2 - y1 + 1)
                cursor += 6
            elif command == 0x06:
                fields = struct.unpack(">HH", packet[cursor:cursor + 4])
                cursor += 4
            else:
                break
        if following == control:
            break
        control = following
    if area is None or fields is None or area[2] <= 0 or area[3] <= 0:
        return None
    x, y, width, height = area
    top = dvd_rle(packet, fields[0], width, (height + 1) // 2)
    bottom = dvd_rle(packet, fields[1], width, height // 2)
    rows = [top[row // 2] if row % 2 == 0 else bottom[row // 2] for row in range(height)]
    # The colour and contrast commands list pixel values 3, 2, 1, then 0. Without a palette, 1 is usually the text.
    palette = {}
    for value in range(4):
        slot, opacity = slots[3 - value], alpha[3 - value]
        rgb = colours[slot] if colours else (255, 255, 255) if value == 1 else (0, 0, 0)
        palette[value] = (*rgb, opacity * 17)
    return {"start": start + shown, "end": None if hidden is None else start + hidden,
            "images": [(x, y, width, height, ("raw", b"".join(rows)), palette)]}


def dvd_events(path, index, ffprobe, cancelled):
    """The subtitles of a DVD track, read packet by packet with FFprobe."""
    streams = run_cancellable([ffprobe, "-v", "error", "-select_streams", str(index), "-show_streams", "-show_data",
                               "-of", "json", str(path)], cancelled)
    stream = (json.loads(streams or "{}").get("streams") or [{}])[0]
    colours = dvd_palette(hexdump_bytes(stream.get("extradata", "")))
    packets = run_cancellable([ffprobe, "-v", "error", "-select_streams", str(index), "-show_packets", "-show_data",
                               "-of", "json", str(path)], cancelled)
    events = []
    for packet in json.loads(packets or "{}").get("packets", []):
        event = dvd_event(hexdump_bytes(packet.get("data", "")), float(packet.get("pts_time") or 0), colours)
        if event:
            events.append(event)
    for event, following in zip(events, events[1:] + [None]):
        if event["end"] is None or (following and event["end"] > following["start"]):
            event["end"] = following["start"] if following else event["start"] + 4
    return events


# Pictures to text.

PREPARING = {"upscale": True, "crop": True, "contrast": True, "invert": True}
LINE_HEIGHT = 48  # Enlarged text lines are about this tall, which suits Tesseract's LSTM models.
INK_LEFT = 12     # Pictures with fewer letter pixels than this are blank, and not read.


def preparing(options):
    """Which picture clean-up steps are on, from the read options: all of them unless turned off."""
    return {step: options.get(step) is not False for step in PREPARING}


def otsu(counts):
    """The level that best splits a histogram of 256 levels in two: midway between the two halves' means at the
    split where they are furthest apart."""
    total = sum(counts)
    weighted = sum(level * count for level, count in enumerate(counts))
    below = below_weighted = 0
    best, cut = -1.0, 110
    for level, count in enumerate(counts):
        below += count
        below_weighted += level * count
        above = total - below
        if not below or not above:
            continue
        dark, light = below_weighted / below, (weighted - below_weighted) / above
        spread = below * above * (dark - light) ** 2
        if spread > best:
            best, cut = spread, (dark + light) / 2
    return cut


def ink_levels(pixels, palette, contrast, invert):
    """How much of a letter each palette index is, 0 to 255, and whether the picture was dark text on light."""
    shades = {index: (0.299 * red + 0.587 * green + 0.114 * blue, alpha)
              for index, (red, green, blue, alpha) in palette.items()}
    used = Counter(pixels) if contrast or invert else {}
    if not contrast:
        # Older Subtext: bright, opaque colours are letters; nothing in between.
        levels = {index: 255 if alpha >= 128 and luma >= 110 else 0 for index, (luma, alpha) in shades.items()}
    else:
        # Each colour as it shows over black, split where the picture's own pixels split best, with a soft edge so
        # anti-aliased letters stay smooth.
        seen = {index: luma * alpha / 255 for index, (luma, alpha) in shades.items()}
        histogram = [0] * 256
        for index, count in used.items():
            histogram[min(255, int(seen.get(index, 0)))] += count
        cut = otsu(histogram) if sum(1 for count in histogram if count) > 1 else 110
        levels = {index: max(0, min(255, round((value - cut + 24) * 255 / 48))) for index, value in seen.items()}
    if invert:
        opaque = sum(count for index, count in used.items() if shades.get(index, (0, 0))[1] >= 128)
        light = sum(count for index, count in used.items()
                    if shades.get(index, (0, 0))[1] >= 128 and levels.get(index, 0) >= 128)
        # Mostly opaque and mostly light: a light box with dark letters on it.
        if len(pixels) and opaque / len(pixels) > 0.7 and opaque and light / opaque > 0.5:
            return {index: (255 - levels.get(index, 0)) if alpha >= 128 else 0
                    for index, (_luma, alpha) in shades.items()}, True
    return levels, False


def ink_rows(mask, width, height):
    """The rows with letters in them, and the box around the letters as (left, top, right, bottom), or None."""
    rows, left, right = [], width, -1
    for row in range(height):
        line = mask[row * width:(row + 1) * width]
        first = line.find(1)
        if first >= 0:
            rows.append(row)
            left, right = min(left, first), max(right, line.rfind(1))
    return rows, ((left, rows[0], right, rows[-1]) if rows else None)


def line_height(rows):
    """The height of the tallest line of text, from the rows with letters in them."""
    tallest, start = 0, None
    for previous, row in zip([None] + rows, rows):
        if previous is None or row - previous > 2:
            start = row
        tallest = max(tallest, row - start + 1)
    return tallest


def ink_picture(image, scale, steps=None):
    """A subtitle picture as dark text on white with a margin, the way Tesseract reads best: the letters dark, and
    everything else, outlines and shadows included, white. `steps` turns the clean-up in PREPARING on or off. None
    when the picture has no letters in it."""
    from PySide6.QtCore import QRect, Qt
    from PySide6.QtGui import QImage, QPainter

    steps = {**PREPARING, **(steps or {})}
    _x, _y, width, height, (kind, data), palette = image
    pixels = pgs_rle(data, width, height) if kind == "pgs" else data
    levels, _inverted = ink_levels(pixels, palette, steps["contrast"], steps["invert"])
    mask = pixels.translate(bytes(1 if levels.get(index, 0) >= 128 else 0 for index in range(256)))
    if mask.count(1) < INK_LEFT:
        return None
    table = [0xFFFFFFFF] * 256
    for index, level in levels.items():
        shade = 255 - level
        table[index] = 0xFF000000 | shade << 16 | shade << 8 | shade
    picture = QImage(pixels, width, height, width, QImage.Format.Format_Indexed8)
    picture.setColorTable(table)
    picture = picture.convertToFormat(QImage.Format.Format_Grayscale8)
    rows, box = ink_rows(mask, width, height)
    if steps["crop"] and box:
        left, top, right, bottom = box
        left, top = max(0, left - 2), max(0, top - 2)
        right, bottom = min(width - 1, right + 2), min(height - 1, bottom + 2)
        picture = picture.copy(QRect(left, top, right - left + 1, bottom - top + 1))
    if steps["upscale"]:
        tall = line_height(rows) * scale
        if 0 < tall < LINE_HEIGHT * 0.85:
            scale *= min(3.0, LINE_HEIGHT / tall)
    if scale != 1:
        picture = picture.scaled(round(picture.width() * scale), round(picture.height() * scale),
                                 Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
    margin = 16
    framed = QImage(picture.width() + margin * 2, picture.height() + margin * 2, QImage.Format.Format_Grayscale8)
    framed.fill(255)
    painter = QPainter(framed)
    painter.drawImage(margin, margin, picture)
    painter.end()
    return framed


def source_picture(image):
    """A subtitle picture in its own colours and transparency, as it shows over the video."""
    from PySide6.QtGui import QImage

    _x, _y, width, height, (kind, data), palette = image
    pixels = pgs_rle(data, width, height) if kind == "pgs" else data
    table = [0] * 256
    for index, (red, green, blue, alpha) in palette.items():
        table[index] = alpha << 24 | red << 16 | green << 8 | blue
    picture = QImage(pixels, width, height, width, QImage.Format.Format_Indexed8)
    picture.setColorTable(table)
    return picture.convertToFormat(QImage.Format.Format_ARGB32)


def pictures_root(host):
    """Where the pictures subtitles were read from are kept for review: in Subtext's own folder in MediaFlo."""
    folder = getattr(host, "data_folder", None)
    folder = folder() if callable(folder) else folder
    root = Path(folder) if folder else Path(tempfile.gettempdir()) / "subtext"
    return root / "pictures"


def pictures_folder(root, srt):
    """The folder of one subtitle file's pictures, named from the file's path."""
    return root / hashlib.sha1(str(Path(srt).resolve()).encode("utf-8")).hexdigest()[:16]


def keep_pictures(work, srt, found, owners, pictures, root):
    """Turn the work folder into the pictures kept for `srt`, with pictures.json listing each subtitle's pictures as
    MediaFlo's Clean up subtitles reads them, replacing any kept for that file before. Returns the index's path."""
    listed = []
    for number, (start, end, _text, events) in enumerate(found, 1):
        shown = [{"source": f"{place:06d}-source.png", "read": f"{place:06d}.png"}
                 for place, owner in enumerate(owners) if owner in events and pictures[place] is not None]
        listed.append({"number": number, "start": round(start, 3), "end": round(end, 3), "pictures": shown})
    index = {"version": 1, "subtitles": str(srt), "cues": listed}
    (Path(work) / "pictures.json").write_text(json.dumps(index, ensure_ascii=False), encoding="utf-8")
    final = pictures_folder(root, srt)
    if final.exists():
        shutil.rmtree(final, ignore_errors=True)
    os.replace(work, final)
    kept = sorted((folder for folder in root.iterdir() if folder.is_dir() and not folder.name.startswith(".")),
                  key=lambda folder: folder.stat().st_mtime, reverse=True)
    for old in kept[PICTURES_KEPT:]:
        shutil.rmtree(old, ignore_errors=True)
    return final / "pictures.json"


def forget_pictures(root, indexes=None, older=None):
    """Delete kept pictures: those listed by the pictures.json files in `indexes`, or with `older`, every folder not
    touched for that many seconds. Only folders directly in `root` are removed. Returns how many were."""
    root = Path(root)
    if not root.is_dir():
        return 0
    if indexes is None:
        now = time.time()
        folders = [folder for folder in root.iterdir() if folder.is_dir()
                   and now - folder.stat().st_mtime > (older or 0)]
    else:
        folders = [Path(index).parent for index in indexes if index]
    gone = 0
    real_root = root.resolve()
    for folder in folders:
        try:
            folder = folder.resolve()
        except OSError:
            continue
        if folder.parent == real_root and folder.is_dir():
            shutil.rmtree(folder, ignore_errors=True)
            gone += 1
    return gone


def tidy(text):
    """Tesseract's text for one picture as subtitle lines: no blank lines or stray spaces, a lone | read as I, and no
    lines of only stray marks, such as - or ., which are specks rather than words."""
    lines = []
    for line in text.replace("\f", "").splitlines():
        line = re.sub(r"\s+", " ", line).strip()
        line = re.sub(r"(?<![\w|])\|(?=[\s\w'’]|$)", "I", line)
        if line and (any(character.isalnum() for character in line) or any(note in line for note in "♪♫")):
            lines.append(line)
    return "\n".join(lines)


def read_pictures(pictures, tesseract, language, folder, cancelled, progress, workers=1, memory=None, keep=False):
    """The text Tesseract reads in each QImage, in order, read in batches so progress and cancelling keep up. With
    more than one worker, that many Tesseracts read batches at once. Pictures that are None are blank and read as "".
    With `keep`, the pictures stay in `folder` as 000012.png, numbered by their place in `pictures`."""
    workers = max(1, min(4, int(workers or 1)))
    size = BATCH if workers == 1 else BATCH // 2
    memory = {} if memory is None else memory
    texts = [""] * len(pictures)
    total = sum(1 for picture in pictures if picture is not None)
    done, lock = [0], threading.Lock()
    stop = Stops(cancelled)
    # Tesseract's own threads only compete when several run at once.
    environment = {**os.environ, "OMP_THREAD_LIMIT": "1"} if workers > 1 else None

    def read(batch, numbers, names):
        listing = Path(folder) / f"pictures-{batch}.txt"
        listing.write_text("\n".join(names) + "\n", encoding="utf-8")
        command = [tesseract, str(listing), "stdout", "-l", language, "--psm", "6"]
        # The LSTM engine reads best; language data without it falls back to Tesseract's own choice.
        if memory.get(("legacy", tesseract, language)):
            output = run_cancellable(command, stop, environment)
        else:
            try:
                output = run_cancellable(command + ["--oem", "1"], stop, environment)
            except RuntimeError:
                output = run_cancellable(command, stop, environment)
                memory[("legacy", tesseract, language)] = True
        pages = output.split("\f")
        for place, number in enumerate(numbers):
            texts[number] = tidy(pages[place]) if place < len(pages) else ""
            if not keep:
                Path(names[place]).unlink(missing_ok=True)
        listing.unlink(missing_ok=True)
        with lock:
            done[0] += len(numbers)
            progress(done[0] / total if total else 1)

    if not total:
        progress(1)
        return texts
    with ThreadPoolExecutor(max_workers=workers) as pool:
        running, numbers, names, batch = set(), [], [], 0
        try:
            for number, picture in enumerate(pictures):
                if stop.is_set():
                    raise Cancelled()
                if picture is not None:
                    # QImages are saved here, on the thread that made them; only Tesseract runs in the pool.
                    name = Path(folder) / f"{number:06d}.png"
                    picture.save(str(name))
                    numbers.append(number)
                    names.append(str(name))
                if numbers and (len(numbers) == size or number == len(pictures) - 1):
                    running.add(pool.submit(read, batch, numbers, names))
                    numbers, names, batch = [], [], batch + 1
                    while len(running) >= workers * 2:
                        finished, running = wait(running, return_when=FIRST_COMPLETED)
                        for future in finished:
                            future.result()
            for future in running:
                future.result()
        except BaseException:
            stop.set()
            raise
    return texts


class Stops:
    """Set when MediaFlo cancels, or when one of several Tesseracts fails and the others should stop too."""

    def __init__(self, cancelled):
        self.cancelled, self.own = cancelled, threading.Event()

    def is_set(self):
        return self.cancelled.is_set() or self.own.is_set()

    def set(self):
        self.own.set()


def run_cancellable(command, cancelled, environment=None, on_line=None):
    """A program's output, stopping it when `cancelled` is set. With `on_line`, each line the program prints is handed
    to it as it comes."""
    process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               env=environment, **HIDDEN)
    if on_line is None:
        while True:
            try:
                output, errors = process.communicate(timeout=0.25)
                break
            except subprocess.TimeoutExpired:
                if cancelled.is_set():
                    process.kill()
                    process.communicate()
                    raise Cancelled()
    else:
        collected = {"out": [], "err": []}

        def drain(stream, kept, hand):
            for raw in iter(stream.readline, b""):
                for line in raw.decode("utf-8", errors="replace").replace("\r", "\n").split("\n"):
                    if line.strip():
                        kept.append(line)
                        if hand:
                            hand(line)

        readers = [threading.Thread(target=drain, args=(process.stdout, collected["out"], on_line), daemon=True),
                   threading.Thread(target=drain, args=(process.stderr, collected["err"], None), daemon=True)]
        for reader in readers:
            reader.start()
        while True:
            try:
                process.wait(timeout=0.25)
                break
            except subprocess.TimeoutExpired:
                if cancelled.is_set():
                    process.kill()
                    process.wait()
                    for reader in readers:
                        reader.join(5)
                    process.stdout.close()
                    process.stderr.close()
                    raise Cancelled()
        for reader in readers:
            reader.join(5)
        process.stdout.close()
        process.stderr.close()
        output, errors = "\n".join(collected["out"]).encode(), "\n".join(collected["err"]).encode()
    if process.returncode != 0:
        message = errors.decode(errors="replace").strip().splitlines()
        raise RuntimeError(f"{Path(command[0]).stem} failed: {message[-1] if message else process.returncode}")
    return output.decode("utf-8", errors="replace")


# Writing SRT.

def srt_time(seconds):
    milliseconds = max(0, int(round(seconds * 1000)))
    hours, rest = divmod(milliseconds, 3600000)
    minutes, rest = divmod(rest, 60000)
    return f"{hours:02d}:{minutes:02d}:{rest // 1000:02d},{rest % 1000:03d}"


def cues(events, texts):
    """[(start, end, text)] from events and their texts: empty ones dropped, and a subtitle shown again straight after
    itself, as fades do, joined into one."""
    return [(start, end, text) for start, end, text, _numbers in sourced_cues(events, texts)]


def sourced_cues(events, texts):
    """Like cues(), with the numbers of the events each cue was read from: [(start, end, text, [event numbers])]."""
    found = []
    for number, (event, text) in enumerate(zip(events, texts)):
        if not text:
            continue
        end = event["end"] if event["end"] is not None else event["start"] + 4
        if found and found[-1][2] == text and event["start"] - found[-1][1] < 0.05:
            found[-1] = (found[-1][0], end, text, found[-1][3] + [number])
        else:
            found.append((event["start"], end, text, [number]))
    return found


def render(found):
    return "".join(f"{number}\n{srt_time(start)} --> {srt_time(end)}\n{text}\n\n"
                   for number, (start, end, text) in enumerate(found, 1))


def default_folder():
    """Where subtitles go unless another folder is chosen: a Subtext folder in the user's videos folder."""
    return str(Path.home() / ("Movies" if sys.platform == "darwin" else "Videos") / "Subtext")


def disc_root(video):
    """The backup folder holding a disc's BDMV or VIDEO_TS folder, for a video inside one, otherwise None."""
    for parent in Path(video).parents:
        if parent.name.upper() in ("BDMV", "VIDEO_TS"):
            return parent.parent
    return None


# Beside a disc backup's BDMV folder, the plugin that made it can name its clips, such as {"names": {"00801":
# "Show - S02E34"}}, as MediaFlo's encoder reads them.
NAMES_FILE = "mediaflo-names.json"


def disc_clip_name(disc, clip):
    """The name the disc's names file gives a clip, or ""."""
    try:
        names = json.loads((Path(disc) / NAMES_FILE).read_text(encoding="utf-8")).get("names")
        name = str(names.get(clip, "")) if isinstance(names, dict) else ""
    except (OSError, ValueError, AttributeError):
        return ""
    return re.sub(r"\s+", " ", re.sub(r'[<>:"/\\|?*\x00-\x1f]', " ", name)).strip(" .")


def subtitle_path(video, language, forced, folder=None, name="", captions=False, suffix=""):
    """Where the subtitles go, named like the video as MediaFlo names subtitles, such as Movie.en.srt, Movie.en.cc.srt
    for CC or SDH, or Movie.en.forced.srt: in `folder`, or beside
    the video when it is None. A disc's clips are named by `name`, the disc's names file, or the disc's folder, as
    "Movie - 00800", and are never put inside the disc's own folders. `suffix`, such as ".en.cc.srt", replaces the language and flags."""
    video = Path(video)
    disc = disc_root(video)
    stem = name or (disc and disc_clip_name(disc, video.stem)) or (
        f"{disc.name} - {video.stem}" if disc and disc.name else video.stem)
    short = LANGUAGES.get(language, (language if len(language) == 2 else "", ""))[0]
    parts = [stem] + ([short] if short else []) + (["cc"] if captions else []) + (["forced"] if forced else [])
    where = Path(folder).expanduser() if folder is not None else disc or video.parent
    return where / (stem + suffix if suffix else ".".join(parts) + ".srt")


def ocr_language(code):
    """Tesseract's code for a language code such as "en", "eng", or "fre", or ""."""
    code = (code or "").strip().lower()
    return next((reading for key, (short, reading) in LANGUAGES.items() if code in (key, short)), "")


class Naming:
    """How a track's subtitles are named: CC/SDH and forced flags and their .cc and .forced tags, each "mediaflo"
    (MediaFlo's detection, from the title and then the text, and MediaFlo's names), "on" (the track's own flags), or
    "off"."""

    def __init__(self, options, host):
        self.host = host
        self.captions_tag = options.get("captionsTag") or "mediaflo"
        self.forced_tag = options.get("forcedTag") or "mediaflo"
        self.follows = hasattr(host, "subtitle_kind") and "mediaflo" in (self.captions_tag, self.forced_tag)
        self.captions, self.forced = bool(options.get("captions")), bool(options.get("forced"))
        self.guessed = False
        if self.follows:
            self.take(host.subtitle_kind(name=options.get("title") or ""))

    def take(self, kind):
        # Only the tags that follow MediaFlo take MediaFlo's answer.
        if self.captions_tag == "mediaflo" and kind.get("captions"):
            self.captions, self.guessed = True, self.guessed or bool(kind.get("guessed"))
        if self.forced_tag == "mediaflo" and kind.get("forced"):
            self.forced, self.guessed = True, self.guessed or bool(kind.get("guessed"))

    def check_text(self, srt):
        """When the title and track said neither, MediaFlo's best guess from the subtitles' text."""
        if self.follows and not self.captions and not self.forced:
            self.take(self.host.subtitle_kind(path=str(srt)))

    def path(self, video, language, folder, name):
        captions = self.captions and self.captions_tag != "off"
        forced = self.forced and self.forced_tag != "off"
        suffix = ""
        if self.follows and hasattr(self.host, "subtitle_suffix"):
            suffix = self.host.subtitle_suffix(LANGUAGES.get(language, (language,))[0], captions, forced)
        return subtitle_path(video, language, forced, folder, name, captions, suffix)


SRT_TIMES = re.compile(r"(\d+):(\d+):(\d+)[,.](\d+)\s*-->\s*(\d+):(\d+):(\d+)[,.](\d+)")
NOCR_PROGRESS = re.compile(r"\bOCR\s+(\d+)\s*/\s*(\d+)")


def parse_srt(text):
    """[(start, end, text)] from an SRT file's text, in seconds, as cues() gives them."""
    def seconds(hours, minutes, secs, fraction):
        return int(hours) * 3600 + int(minutes) * 60 + int(secs) + int(fraction.ljust(3, "0")[:3]) / 1000

    events, texts = [], []
    for block in re.split(r"\n\s*\n", text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")):
        lines = block.strip("\n").split("\n")
        for number, line in enumerate(lines[:2]):
            found = SRT_TIMES.search(line)
            if found:
                events.append({"start": seconds(*found.groups()[:4]), "end": seconds(*found.groups()[4:])})
                texts.append("\n".join(part.strip() for part in lines[number + 1:] if part.strip()))
                break
    return cues(events, texts)


def seconv_failure(command, seconv_output):
    """Why seconv failed, in its own words. Run on a pipe it prints no error text, so the failed run is asked again for
    its --json report, which does: this is quick, as the usual failures, such as a bad database, come before any
    reading."""
    try:
        said = subprocess.run([*command, "--json"], capture_output=True, text=True, timeout=120, **HIDDEN).stdout
        report = json.loads(said)
        problems = list(report.get("errors") or []) or [entry.get("error") for entry in report.get("files") or []
                                                         if entry.get("error")]
    except (OSError, subprocess.SubprocessError, ValueError, AttributeError):
        problems = []
    return re.sub(r"\s+", " ", problems[0]).strip() if problems else seconv_output


def read_nocr(path, index, kind, found, cancelled, host, status):
    """The cues Subtitle Edit's nOCR reads in one track: the track is taken out of the video untouched, as a .sup for
    Blu-ray or a one-track Matroska file for DVD (FFmpeg can't write a VobSub .idx and .sub, and seconv reads
    VobSub from Matroska), then read by seconv. Returns [(start, end, text)]."""
    with tempfile.TemporaryDirectory(prefix="subtext-") as folder:
        work = Path(folder)
        (work / "text").mkdir()
        source = work / ("track.sup" if kind == "PGS" else "track.mkv")
        run_cancellable([found["ffmpeg"], "-nostdin", "-v", "error", "-y", "-i", str(path), "-map", f"0:{index}",
                         "-c", "copy", "-f", "sup" if kind == "PGS" else "matroska", str(source)], cancelled)
        if not source.is_file() or source.stat().st_size == 0:
            raise RuntimeError("That track has no subtitles to read.")
        host.report(status, 0.1)

        def progress(line):
            seen = NOCR_PROGRESS.search(line)
            if seen and int(seen.group(2)):
                host.report(status, 0.1 + 0.9 * min(1, int(seen.group(1)) / int(seen.group(2))))

        command = [found["seconv"], str(source), "subrip", "--ocr-engine:nocr", f"--ocr-db:{found['nocrDatabase']}",
                   f"--output-folder:{work / 'text'}", "--overwrite"]
        try:
            run_cancellable(command, cancelled, on_line=progress)
        except RuntimeError as error:
            if cancelled.is_set():
                raise Cancelled() from None
            raise RuntimeError(f"seconv failed: {seconv_failure(command, str(error).split(': ', 1)[-1])}") from None
        written = sorted((srt for srt in (work / "text").glob("*.srt")), key=lambda srt: (".forced." in srt.name, srt.name))
        if not written:
            return []
        return parse_srt(written[0].read_text(encoding="utf-8-sig", errors="replace"))


def save_srt(found_cues, path, language, save_in, naming, target, options):
    """Writes the cues as the track's SRT file, named as `naming` says once the text has shown whether it is CC or
    forced, and not over a file already there unless asked to. Returns the file's path."""
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f".{target.name}.part")
    temporary.write_text(render(found_cues), encoding="utf-8")
    naming.check_text(temporary)
    named = naming.path(path, language, save_in, options.get("name") or "")
    if named != target and named.exists() and not options.get("overwrite"):
        temporary.unlink(missing_ok=True)
        raise RuntimeError(f"{named.name} is already there. Turn on Replace subtitles already there to replace it.")
    os.replace(temporary, named)
    return named


def read_track(options, host):
    """Reads one picture subtitle track and writes its SRT. Returns {"srt", "cues", "language"}."""
    path, index, kind = Path(options["path"]), int(options["index"]), options.get("kind", "PGS")
    found = tools(options, host.memory, host)
    nocr = options.get("ocrEngine") == "nocr"
    if nocr and not found["seconv"]:
        raise RuntimeError("Subtitle Edit's seconv was not found. Subtext's settings show how to install it.")
    if nocr and not found["nocrDatabase"]:
        chosen = options.get("nocrDatabase", "")
        raise RuntimeError(f"The nOCR database {chosen} was not found. Choose a .nocr file in Subtext's settings." if chosen
                           else "No nOCR database (Latin.nocr) was found. Subtext's settings show how to get one.")
    if not nocr and not found["tesseract"]:
        raise RuntimeError("Tesseract was not found. Subtext's settings show how to install it.")
    if not found["ffmpeg"] or not found["ffprobe"]:
        raise RuntimeError("FFmpeg was not found. Install FFmpeg.")
    language = options.get("language") or "und"
    fallback = options.get("fallbackLanguage") or "eng"
    if fallback == "mediaflo":
        # MediaFlo's default subtitle language, for reading and naming tracks that don't say theirs.
        default = (host.subtitle_settings() if hasattr(host, "subtitle_settings") else {}).get("defaultLanguage", "")
        fallback = ocr_language(default) or "eng"
        if language == "und" and ocr_language(default):
            language = next(key for key, value in LANGUAGES.items() if value[1] == fallback)
    installed = [] if nocr else found["languages"]
    if installed and fallback not in installed:
        fallback = "eng" if "eng" in installed else installed[0]
    reading = LANGUAGES.get(language, ("", ""))[1] or fallback
    if installed and reading not in installed:
        reading = fallback
    save_in = None if options.get("saveTo") == "beside" else (options.get("folder") or default_folder())
    naming = Naming(options, host)
    target = naming.path(path, language, save_in, options.get("name") or "")
    if target.exists() and not options.get("overwrite"):
        raise RuntimeError(f"{target.name} is already there. Turn on Replace subtitles already there to replace it.")
    cancelled = host.cancelled
    host.report(f"Taking the subtitles out of {path.name}", 0)
    if nocr:
        found_cues = read_nocr(path, index, kind, found, cancelled, host, f"Reading {path.name} with nOCR")
        if not found_cues:
            raise RuntimeError("No text could be read from that track.")
        named = save_srt(found_cues, path, language, save_in, naming, target, options)
        return {"srt": str(named), "cues": len(found_cues), "language": "nocr", "captions": naming.captions,
                "forced": naming.forced, "guessed": naming.guessed, "pictures": ""}
    with tempfile.TemporaryDirectory(prefix="subtext-") as folder:
        if kind == "PGS":
            sup = Path(folder) / "track.sup"
            run_cancellable([found["ffmpeg"], "-nostdin", "-v", "error", "-y", "-i", str(path), "-map", f"0:{index}",
                             "-c", "copy", "-f", "sup", str(sup)], cancelled)
            events, scale = pgs_events(sup.read_bytes()), 1
        else:
            events, scale = dvd_events(path, index, found["ffprobe"], cancelled), 2
        if not events:
            raise RuntimeError("That track has no subtitles to read.")
        status = f"Reading {len(events)} subtitles in {path.name}"
        host.report(status, 0.1)
        steps = preparing(options)
        # The pictures are kept for review in Clean up subtitles, unless turned off.
        keep = options.get("keepPictures") is not False
        root = pictures_root(host) if keep else None
        work = Path(folder)
        if keep:
            root.mkdir(parents=True, exist_ok=True)
            work = Path(tempfile.mkdtemp(prefix=".part-", dir=root))
        pictures, owners = [], []
        try:
            for number, event in enumerate(events):
                if cancelled.is_set():
                    raise Cancelled()
                # Top to bottom, then left to right, as the text reads.
                for image in sorted(event["images"], key=lambda image: (image[1], image[0])):
                    picture = ink_picture(image, scale, steps)
                    if keep and picture is not None:
                        source_picture(image).save(str(work / f"{len(pictures):06d}-source.png"))
                    pictures.append(picture)
                    owners.append(number)
            texts = read_pictures(pictures, found["tesseract"], reading, str(work), cancelled,
                                  lambda done: host.report(status, 0.1 + 0.9 * done), options.get("workers") or 1,
                                  host.memory, keep)
        except BaseException:
            if keep:
                shutil.rmtree(work, ignore_errors=True)
            raise
    joined = [""] * len(events)
    for number, text in zip(owners, texts):
        if text:
            joined[number] = f"{joined[number]}\n{text}" if joined[number] else text
    sourced = sourced_cues(events, joined)
    found_cues = [cue[:3] for cue in sourced]
    if not found_cues:
        if keep:
            shutil.rmtree(work, ignore_errors=True)
        raise RuntimeError("No text could be read from that track.")
    try:
        named = save_srt(found_cues, path, language, save_in, naming, target, options)
    except BaseException:
        if keep:
            shutil.rmtree(work, ignore_errors=True)
        raise
    index = keep_pictures(work, named, sourced, owners, pictures, root) if keep else None
    return {"srt": str(named), "cues": len(found_cues), "language": reading, "captions": naming.captions,
            "forced": naming.forced, "guessed": naming.guessed, "pictures": str(index) if index else ""}


# MediaFlo's worker functions.

def action(name, options, host):
    if name == "scan":
        ffprobe = tools(options, host.memory, host)["ffprobe"]
        videos = []
        for path in options.get("paths") or []:
            try:
                videos.append({"path": path, "tracks": picture_tracks(path, ffprobe), "error": ""})
            except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
                videos.append({"path": path, "tracks": [], "error": str(error)})
        return json.dumps(videos)
    if name == "read":
        try:
            return json.dumps({**read_track(options, host), "path": options["path"], "index": int(options["index"])})
        except Cancelled:
            raise RuntimeError("Stopped.") from None
    raise ValueError(f"Subtext has no action called {name}.")


def query(name, options, host):
    if name == "tools":
        return json.dumps(tools(options, host.memory, host))
    if name == "folder":
        # The folder subtitles are saved to, made if it isn't there yet so it can be opened.
        folder = Path(options.get("folder") or default_folder()).expanduser()
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError:
            return ""
        return str(folder)
    if name == "forget":
        # Pictures kept for review: those of the subtitles named, or with "older", any left from earlier sessions.
        older = options.get("older")
        indexes = None if older is not None else list(options.get("pictures") or [])
        return str(forget_pictures(pictures_root(host), indexes, float(older) if older is not None else None))
    return ""
