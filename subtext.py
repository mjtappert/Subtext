"""Subtext's worker: reads picture subtitles (Blu-ray PGS and DVD VobSub) from videos and writes them as SRT text.

MediaFlo runs action() on a worker thread and query() on the main thread. Pictures come out of the video with FFmpeg,
are decoded here, turned into dark text on white with Qt, and read by Tesseract in batches."""
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

PICTURE_CODECS = {"hdmv_pgs_subtitle": "PGS", "dvd_subtitle": "DVD"}
BATCH = 40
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

def program(name, chosen=""):
    """The path of `name` (ffmpeg, ffprobe, tesseract): the one chosen in Subtext's settings, else one on PATH or in
    the usual install folders, else ""."""
    if chosen and Path(chosen).is_file():
        return str(chosen)
    found = shutil.which(name)
    if found:
        return found
    folders = ["/opt/homebrew/bin", "/usr/local/bin"]
    if sys.platform == "win32":
        folders = [os.path.expandvars(r"%ProgramFiles%\Tesseract-OCR"),
                   os.path.expandvars(r"%LocalAppData%\Programs\Tesseract-OCR")]
    for folder in folders:
        for candidate in (Path(folder) / name, Path(folder) / f"{name}.exe"):
            if candidate.is_file():
                return str(candidate)
    return ""


def tools(options, memory, host=None):
    """{"ffmpeg", "ffprobe", "tesseract": paths or "", "version": Tesseract's version or "", "languages": its installed
    languages}. These are kept in `memory` until the chosen Tesseract changes, as asking for them takes a moment."""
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
    # MediaFlo 1.14.7+ shares the FFmpeg it uses, which may be its own copy rather than one on PATH.
    shared = getattr(host, "tool", None)
    return {"ffmpeg": program("ffmpeg", options.get("ffmpeg") or (shared("ffmpeg") if shared else "")),
            "ffprobe": program("ffprobe", options.get("ffprobe") or (shared("ffprobe") if shared else "")),
            "tesseract": tesseract, "defaultFolder": default_folder(), **memory[key]}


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

def ink_picture(image, scale):
    """A subtitle picture as dark text on white with a margin, the way Tesseract reads best: bright, opaque colours
    are the letters, and everything else, outlines and shadows included, is background."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QImage, QPainter

    _x, _y, width, height, (kind, data), palette = image
    pixels = pgs_rle(data, width, height) if kind == "pgs" else data
    table = [0xFFFFFFFF] * 256
    for index, (red, green, blue, alpha) in palette.items():
        if alpha >= 128 and 0.299 * red + 0.587 * green + 0.114 * blue >= 110:
            table[index] = 0xFF000000
    picture = QImage(pixels, width, height, width, QImage.Format.Format_Indexed8)
    picture.setColorTable(table)
    picture = picture.convertToFormat(QImage.Format.Format_Grayscale8)
    if scale != 1:
        picture = picture.scaled(int(width * scale), int(height * scale), Qt.AspectRatioMode.IgnoreAspectRatio,
                                 Qt.TransformationMode.SmoothTransformation)
    margin = 16
    framed = QImage(picture.width() + margin * 2, picture.height() + margin * 2, QImage.Format.Format_Grayscale8)
    framed.fill(255)
    painter = QPainter(framed)
    painter.drawImage(margin, margin, picture)
    painter.end()
    return framed


def tidy(text):
    """Tesseract's text for one picture as subtitle lines: no blank lines or stray spaces, and a lone | read as I."""
    lines = []
    for line in text.replace("\f", "").splitlines():
        line = re.sub(r"\s+", " ", line).strip()
        line = re.sub(r"(?<![\w|])\|(?=[\s\w'’]|$)", "I", line)
        if line:
            lines.append(line)
    return "\n".join(lines)


def read_pictures(pictures, tesseract, language, folder, cancelled, progress):
    """The text Tesseract reads in each QImage, in order, read in batches so progress and cancelling keep up."""
    texts = []
    for first in range(0, len(pictures), BATCH):
        if cancelled.is_set():
            raise Cancelled()
        names = []
        for number, picture in enumerate(pictures[first:first + BATCH], first):
            name = Path(folder) / f"{number:06d}.png"
            picture.save(str(name))
            names.append(str(name))
        listing = Path(folder) / "pictures.txt"
        listing.write_text("\n".join(names) + "\n", encoding="utf-8")
        pages = run_cancellable([tesseract, str(listing), "stdout", "-l", language, "--psm", "6"], cancelled).split("\f")
        texts.extend(tidy(pages[index]) if index < len(pages) else "" for index in range(len(names)))
        progress(len(texts) / len(pictures))
    return texts


def run_cancellable(command, cancelled):
    """A program's output, stopping it when `cancelled` is set."""
    process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **HIDDEN)
    while True:
        try:
            output, errors = process.communicate(timeout=0.25)
            break
        except subprocess.TimeoutExpired:
            if cancelled.is_set():
                process.kill()
                process.communicate()
                raise Cancelled()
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
    found = []
    for event, text in zip(events, texts):
        if not text:
            continue
        end = event["end"] if event["end"] is not None else event["start"] + 4
        if found and found[-1][2] == text and event["start"] - found[-1][1] < 0.05:
            found[-1] = (found[-1][0], end, text)
        else:
            found.append((event["start"], end, text))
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


def subtitle_path(video, language, forced, folder=None, name="", captions=False, suffix=""):
    """Where the subtitles go, named like the video as MediaFlo names subtitles, such as Movie.en.srt, Movie.en.cc.srt
    for CC or SDH, or Movie.en.forced.srt: in `folder`, or beside
    the video when it is None. A disc's clips are named after the disc's folder, as "Movie - 00800", or `name`, and
    are never put inside the disc's own folders. `suffix`, such as ".en.cc.srt", replaces the language and flags."""
    video = Path(video)
    disc = disc_root(video)
    stem = name or (f"{disc.name} - {video.stem}" if disc and disc.name else video.stem)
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


def read_track(options, host):
    """Reads one picture subtitle track and writes its SRT. Returns {"srt", "cues", "language"}."""
    path, index, kind = Path(options["path"]), int(options["index"]), options.get("kind", "PGS")
    found = tools(options, host.memory, host)
    if not found["tesseract"]:
        raise RuntimeError("Tesseract was not found. Subtext's settings link to the Tesseract install guide.")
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
    installed = found["languages"]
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
        pictures, owners = [], []
        for number, event in enumerate(events):
            if cancelled.is_set():
                raise Cancelled()
            for image in sorted(event["images"], key=lambda image: image[1]):
                pictures.append(ink_picture(image, scale))
                owners.append(number)
        texts = read_pictures(pictures, found["tesseract"], reading, folder, cancelled,
                              lambda done: host.report(status, 0.1 + 0.9 * done))
    joined = [""] * len(events)
    for number, text in zip(owners, texts):
        if text:
            joined[number] = f"{joined[number]}\n{text}" if joined[number] else text
    found_cues = cues(events, joined)
    if not found_cues:
        raise RuntimeError("No text could be read from that track.")
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f".{target.name}.part")
    temporary.write_text(render(found_cues), encoding="utf-8")
    naming.check_text(temporary)
    named = naming.path(path, language, save_in, options.get("name") or "")
    if named != target and named.exists() and not options.get("overwrite"):
        temporary.unlink(missing_ok=True)
        raise RuntimeError(f"{named.name} is already there. Turn on Replace subtitles already there to replace it.")
    os.replace(temporary, named)
    return {"srt": str(named), "cues": len(found_cues), "language": reading, "captions": naming.captions,
            "forced": naming.forced, "guessed": naming.guessed}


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
    return ""
