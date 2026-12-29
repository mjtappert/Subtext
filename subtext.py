"""Subtext's worker: reads picture subtitles (Blu-ray PGS and DVD VobSub) from videos and writes them as SRT text.

MediaFlo runs action() on a worker thread and query() on the main thread. Pictures come out of the video with FFmpeg,
are decoded here, turned into dark text on white with Qt, and read by Tesseract in batches. Or, with the nOCR engine,
the track is handed to Subtitle Edit's command-line converter (seconv), which reads it with its own pattern matching."""
import hashlib
import json
import os
import platform as platform_info
import re
import shutil
import stat
import struct
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import zipfile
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


def seconv_program(chosen="", data=None):
    """The seconv program: the one chosen in Subtext's settings, else the copy Subtext installed in its data folder
    `data`, else one on PATH or where Subtitle Edit installs it, else ""."""
    if chosen and Path(chosen).is_file():
        return str(chosen)
    return installed_seconv(data) or program("seconv", "", seconv_folders())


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


def nocr_database(chosen="", seconv="", platform=None, env=None, home=None, data=None):
    """The nOCR database to read with: the one chosen in Subtext's settings, else the one Subtext installed in its data
    folder `data`, else Latin.nocr in Subtitle Edit's data folder, else ""."""
    if chosen and Path(chosen).expanduser().is_file():
        return str(Path(chosen).expanduser())
    if chosen:
        return ""
    installed = installed_database(data)
    if installed:
        return installed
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


# Installing nOCR: Subtitle Edit's SeConv program and one nOCR database, into Subtext's own data folder.

GITHUB = "https://api.github.com/repos/SubtitleEdit/subtitleedit"
OCR_RAW = "https://github.com/SubtitleEdit/subtitleedit/raw/main/Ocr/"
SECONV_ASSET = re.compile(r"^SeConv-(Linux|macOS|Windows)-(x64|ARM64)\.(tar\.gz|zip)$", re.IGNORECASE)
DATABASE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*\.nocr$")
SYSTEMS = {"linux": "Linux", "darwin": "macOS", "win32": "Windows"}
CPUS = {"x86_64": "x64", "amd64": "x64", "x64": "x64", "aarch64": "ARM64", "arm64": "ARM64"}
UNPACKED_LIMIT = 2 * 1024 ** 3  # An archive that unpacks to more than this is not SeConv.
STAGING = ".staging-"


class InstallError(Exception):
    """Why an install failed, in words for the person using Subtext."""


def site_name(url):
    """The name of the site a URL is on, for messages: GitHub, or the address."""
    host = re.sub(r"^\w+://", "", str(url)).split("/", 1)[0]
    return "GitHub" if host.endswith(("github.com", "githubusercontent.com")) else host or t("the download site")


def _same(text):
    return text


# MediaFlo 1.19.4 and later translate a worker's messages with host.tr(); actions point this at it, so what the install
# says reaches the window in MediaFlo's language. Without it the messages stay English.
translate = _same


def use_host(host):
    """Say messages in the language of `host`'s interface, where it can translate."""
    global translate
    found = getattr(host, "tr", None)
    translate = found if callable(found) else _same


def t(text, **values):
    """`text` in the interface language, with its {names} filled in from `values`. Write the English with the names in it,
    as locale/fr.po has it."""
    try:
        said = translate(text)
    except Exception:  # a host that can't translate leaves the English
        said = text
    if not values:
        return said
    try:
        return said.format(**values)
    except (KeyError, IndexError, ValueError):
        return text.format(**values)


def seconv_download(platform=None, machine=None):
    """("Linux", "x64") and the like: the SeConv download for this system and processor. Raises InstallError for one
    Subtitle Edit has no SeConv for."""
    platform = platform or sys.platform
    machine = platform_info.machine() if machine is None else machine
    system = SYSTEMS.get("linux" if platform.startswith("linux") else platform)
    cpu = CPUS.get(str(machine).lower())
    if not system or not cpu:
        raise InstallError(t("Subtitle Edit has no SeConv download for {platform} on a {machine} processor.", platform=platform, machine=machine or t("unknown")))
    return system, cpu


def seconv_asset_name(platform=None, machine=None):
    """The file name of the SeConv download for this system, such as SeConv-Linux-x64.tar.gz."""
    system, cpu = seconv_download(platform, machine)
    return f"SeConv-{system}-{cpu}.{'tar.gz' if system == 'Linux' else 'zip'}"


def pick_asset(release, platform=None, machine=None):
    """The asset of a GitHub release `release` that is SeConv for this system, or None. Names are matched without
    regard to case and without the version, so a rename of the files doesn't break this."""
    system, cpu = seconv_download(platform, machine)
    for asset in release.get("assets") or []:
        found = SECONV_ASSET.match(str(asset.get("name", "")))
        if found and found.group(1).lower() == system.lower() and found.group(2).lower() == cpu.lower():
            return asset
    return None


def http_get(url, stream=False, api=False):
    import requests
    headers = {"User-Agent": "Subtext (a MediaFlo plugin)"}
    if api:
        headers["Accept"] = "application/vnd.github+json"
    return requests.get(url, stream=stream, timeout=(15, 60), headers=headers)


def fetch(get, url, stream=False, api=False):
    """The response of `get(url)`, or an InstallError saying what went wrong."""
    try:
        response = get(url, stream, api)
    except OSError as error:  # requests' exceptions are OSErrors.
        raise InstallError(t("Could not reach {site}. Check the internet connection and try again.", site=site_name(url))) from error
    code = response.status_code
    if code >= 400:
        headers, text = getattr(response, "headers", {}) or {}, ""
        try:
            text = response.text or ""
        except (OSError, ValueError):
            pass
        response.close()
        if code in (403, 429) and (str(headers.get("X-RateLimit-Remaining", "")) == "0" or "rate limit" in text.lower()):
            raise InstallError(t("GitHub's limit on requests was reached. Wait a few minutes (up to an hour) and try again, "
                             "or use Install from downloaded files."))
        if code == 404:
            raise InstallError(t("{site} has no {name}.", site=site_name(url), name=url.rsplit("/", 1)[-1] or url))
        raise InstallError(t("{site} answered with error {code}. Try again later.", site=site_name(url), code=code))
    return response


def github_json(get, url):
    response = fetch(get, url, api=True)
    try:
        return response.json()
    except ValueError as error:
        raise InstallError(t("GitHub's answer was not understood. Try again later.")) from error
    finally:
        response.close()


def find_seconv_release(get, platform=None, machine=None):
    """(release, asset): the newest Subtitle Edit release that has SeConv for this system. The latest release is
    asked first; where it has none (Subtitle Edit's newest versions may be marked as pre-releases, which "latest"
    skips), the newest release that does is used."""
    seconv_download(platform, machine)
    try:
        release = github_json(get, f"{GITHUB}/releases/latest")
        asset = pick_asset(release, platform, machine) if isinstance(release, dict) else None
        if asset:
            return release, asset
    except InstallError as error:
        if "has no" not in str(error):
            raise
    releases = github_json(get, f"{GITHUB}/releases?per_page=30")
    for release in releases if isinstance(releases, list) else []:
        if isinstance(release, dict) and not release.get("draft"):
            asset = pick_asset(release, platform, machine)
            if asset:
                return release, asset
    raise InstallError(t("No Subtitle Edit release has {name}, the SeConv for this computer. Look on the Subtitle Edit releases page.",
                     name=seconv_asset_name(platform, machine)))


def list_databases(get):
    """[{"name": "Latin", "file": "Latin.nocr", "size": n, "sha": git blob sha}] of the nOCR databases in Subtitle
    Edit's Ocr folder, Latin first."""
    listed = github_json(get, f"{GITHUB}/contents/Ocr")
    found = [{"name": entry["name"][:-5], "file": entry["name"], "size": int(entry.get("size") or 0), "sha": entry.get("sha", "")}
             for entry in listed if isinstance(listed, list) and isinstance(entry, dict) and entry.get("type") == "file"
             and DATABASE_NAME.match(str(entry.get("name", "")))]
    return sorted(found, key=lambda entry: (entry["name"] != "Latin", entry["name"].lower()))


def version_numbers(text):
    found = re.search(r"\d+(?:\.\d+)*", str(text or ""))
    return tuple(int(part) for part in found.group(0).split(".")) if found else ()


def data_folder(host):
    """Subtext's own data folder in MediaFlo, or None where the host has none."""
    folder = getattr(host, "data_folder", None)
    folder = folder() if callable(folder) else folder
    return Path(folder) if folder else None


def nocr_root(data):
    return Path(data) / "nocr"


def installed_seconv(data):
    """The seconv program Subtext installed in its data folder, or ""."""
    if not data:
        return ""
    for name in ("seconv", "seconv.exe"):
        candidate = nocr_root(data) / "seconv" / name
        if candidate.is_file():
            return str(candidate)
    return ""


def install_record(data):
    try:
        record = json.loads((nocr_root(data) / "installed.json").read_text(encoding="utf-8"))
        return record if isinstance(record, dict) else {}
    except (OSError, ValueError):
        return {}


def installed_databases(data):
    """The nOCR databases Subtext installed, by file name."""
    if not data or not nocr_root(data).is_dir():
        return []
    return sorted((path.name for path in nocr_root(data).glob("*.nocr") if path.is_file()), key=lambda name: (name != "Latin.nocr", name.lower()))


def installed_database(data):
    """The nOCR database to read with out of those Subtext installed: the last one installed, else Latin.nocr, else the
    first, or ""."""
    names = installed_databases(data)
    if not names:
        return ""
    wanted = install_record(data).get("database")
    return str(nocr_root(data) / (wanted if wanted in names else names[0]))


def downloads_folders(home=None):
    """The user's Downloads folder, as the desktop names it and as ~/Downloads, where they exist."""
    folders = []
    try:
        from PySide6.QtCore import QStandardPaths
        folders.append(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DownloadLocation))
    except ImportError:
        pass
    folders.append(str(Path(home or Path.home()) / "Downloads"))
    found = []
    for folder in folders:
        if folder and Path(folder).is_dir() and Path(folder) not in found:
            found.append(Path(folder))
    return found


def downloads_found(platform=None, machine=None, folders=None):
    """{"seconv": path, "databases": [paths]}: the SeConv archive for this system and the .nocr files that are in the
    Downloads folder, newest SeConv first. A browser's "(1)" copy counts."""
    try:
        name = seconv_asset_name(platform, machine)
    except InstallError:
        name = ""
    pattern = re.compile(r"^" + re.escape(name.split(".", 1)[0]) + r"(?:[ _-]?\(\d+\))?\." + re.escape(name.split(".", 1)[1])
                         + r"$", re.IGNORECASE) if name else None
    archives, databases = [], {}
    for folder in downloads_folders() if folders is None else [Path(folder) for folder in folders]:
        try:
            entries = [entry for entry in folder.iterdir() if entry.is_file()]
        except OSError:
            continue
        for entry in entries:
            if pattern and pattern.match(entry.name):
                archives.append(entry)
            elif DATABASE_NAME.match(entry.name) and entry.stat().st_size > 0:
                databases.setdefault(entry.name, entry)
    archives.sort(key=lambda entry: entry.stat().st_mtime, reverse=True)
    return {"seconv": str(archives[0]) if archives else "",
            "databases": [str(databases[key]) for key in sorted(databases, key=lambda key: (key != "Latin.nocr", key.lower()))]}


def install_state(data, platform=None, machine=None):
    """What the settings need for installing nOCR: the SeConv download's name for this computer (or why there is none),
    what Subtext has installed, and what is waiting in Downloads."""
    try:
        name, problem = seconv_asset_name(platform, machine), ""
    except InstallError as error:
        name, problem = "", str(error)
    record = install_record(data) if data else {}
    return {"seconvAsset": name, "seconvAssetProblem": problem, "installFolder": str(nocr_root(data)) if data else "",
            "installed": {"seconv": installed_seconv(data), "database": installed_database(data),
                          "databases": installed_databases(data), "release": record.get("release", "")},
            "downloads": downloads_found(platform, machine)}


# Unpacking safely.

def safe_name(name):
    """Whether an archive member's name stays inside the folder it is unpacked into."""
    text = str(name).replace("\\", "/")
    if text.startswith("/") or re.match(r"^[A-Za-z]:", text) or "\x00" in text:
        return False
    return ".." not in text.split("/")


def unpack(archive, folder, cancelled, what="SeConv"):
    """Unpack a .zip or .tar.gz into `folder`, refusing members that would land outside it."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    try:
        if zipfile.is_zipfile(archive):
            with zipfile.ZipFile(archive) as bundle:
                infos = bundle.infolist()
                if sum(info.file_size for info in infos) > UNPACKED_LIMIT:
                    raise InstallError(t("That archive unpacks to far more than {what} should, so it was not opened.", what=what))
                for info in infos:
                    if not safe_name(info.filename):
                        raise InstallError(t("The archive holds an unsafe path ({name}), so it was not opened.", name=info.filename))
                    mode = info.external_attr >> 16
                    if stat.S_ISLNK(mode):
                        raise InstallError(t("The archive holds a link ({name}), so it was not opened.", name=info.filename))
                for info in infos:
                    if cancelled.is_set():
                        raise Cancelled()
                    target = Path(bundle.extract(info, folder))
                    mode = info.external_attr >> 16
                    if target.is_file() and mode & 0o111:
                        target.chmod(target.stat().st_mode | 0o755)
        elif tarfile.is_tarfile(archive):
            with tarfile.open(archive) as bundle:
                members = bundle.getmembers()
                if sum(member.size for member in members) > UNPACKED_LIMIT:
                    raise InstallError(t("That archive unpacks to far more than {what} should, so it was not opened.", what=what))
                for member in members:
                    if not safe_name(member.name):
                        raise InstallError(t("The archive holds an unsafe path ({name}), so it was not opened.", name=member.name))
                    if member.issym() or member.islnk():
                        inside = str(Path(member.name).parent / member.linkname) if member.issym() else member.linkname
                        if not safe_name(member.linkname) or not safe_name(os.path.normpath(inside).replace("\\", "/")):
                            raise InstallError(t("The archive holds a link out of its folder ({name}), so it was not opened.", name=member.name))
                    elif not (member.isfile() or member.isdir()):
                        raise InstallError(t("The archive holds something that is not a file ({name}), so it was not opened.", name=member.name))
                options = {"filter": "data"} if hasattr(tarfile, "data_filter") else {}
                for member in members:
                    if cancelled.is_set():
                        raise Cancelled()
                    bundle.extract(member, folder, **options)
        else:
            raise InstallError(t("{name} is not a .zip or .tar.gz archive.", name=Path(archive).name))
    except (OSError, zipfile.BadZipFile, tarfile.TarError, EOFError) as error:
        raise InstallError(t("Could not unpack {name}: {error}", name=Path(archive).name, error=error)) from error


def find_seconv(folder):
    """The seconv program in an unpacked folder, the least deep one, or None."""
    found = [path for path in Path(folder).rglob("*") if path.is_file() and path.name.lower() in ("seconv", "seconv.exe")]
    return min(found, key=lambda path: len(path.parts)) if found else None


def prepare_program(program_path):
    """Make seconv runnable: executable on Linux and macOS, and on macOS without the download's quarantine mark."""
    if sys.platform != "win32":
        Path(program_path).chmod(Path(program_path).stat().st_mode | 0o755)
    if sys.platform == "darwin":
        try:
            subprocess.run(["xattr", "-dr", "com.apple.quarantine", str(Path(program_path).parent)], capture_output=True,
                           timeout=60)
        except (OSError, subprocess.SubprocessError):
            pass


def check_seconv(program_path):
    """seconv's version after making sure it runs and has nOCR (Subtitle Edit 5 or later), else an InstallError."""
    prepare_program(program_path)
    version = seconv_version(str(program_path))
    if not version:
        raise InstallError(t("The seconv that was installed does not run on this computer. It may be for another system "
                     "or processor, or damaged. Nothing was changed."))
    if version_numbers(version) < (5,):
        raise InstallError(t("That seconv is from Subtitle Edit {version}, which has no nOCR. Subtitle Edit 5 or later is needed. "
                     "Nothing was changed.", version=version))
    return version


LIBRARY_FILES = re.compile(r"^(lib.*|.*\.(so|dll|dylib|xml|json)|license.*)$", re.IGNORECASE)


def stage_program(program_path, staging):
    """Copy a plain seconv program, with the libraries unpacked beside it, into a new folder in `staging`."""
    program_path, target = Path(program_path), Path(staging) / "seconv"
    target.mkdir(parents=True)
    siblings = [path for path in program_path.parent.iterdir() if path.is_file()]
    shutil.copy2(program_path, target / program_path.name)
    if len(siblings) <= 40:  # A folder of unrelated files, such as Downloads, is not an unpacked SeConv.
        for path in siblings:
            if path != program_path and LIBRARY_FILES.match(path.name):
                shutil.copy2(path, target / path.name)
    return target


def stage_archive(archive, staging, cancelled):
    """Unpack a SeConv archive in `staging` and return the folder that holds seconv with its libraries."""
    unpacked = Path(staging) / "unpacked"
    unpack(archive, unpacked, cancelled)
    found = find_seconv(unpacked)
    if not found:
        raise InstallError(t("{name} has no seconv in it. SeConv comes as SeConv-<system>-<processor>.zip or .tar.gz.", name=Path(archive).name))
    target = Path(staging) / "seconv"
    shutil.move(str(found.parent), str(target))
    return target


def swap_folder(new, final, what="seconv"):
    """Put `new` where `final` is, keeping what was there until the new one is in place."""
    final = Path(final)
    old = final.with_name(final.name + ".old")
    shutil.rmtree(old, ignore_errors=True)
    if final.exists():
        try:
            final.rename(old)
        except OSError as error:
            raise InstallError(t("Could not replace the installed {what} ({error}). Is it running? Nothing was changed.", what=what, error=error)) from error
    try:
        Path(new).rename(final)
    except OSError as error:
        if old.exists():
            old.rename(final)
        raise InstallError(t("Could not put the new {what} in place ({error}). The old one was kept.", what=what, error=error)) from error
    shutil.rmtree(old, ignore_errors=True)


def clear_staging(root):
    root = Path(root)
    if root.is_dir():
        for leftover in root.glob(STAGING + "*"):
            shutil.rmtree(leftover, ignore_errors=True)
        for leftover in root.glob("*.old"):
            if not (root / leftover.stem).exists():
                leftover.rename(root / leftover.stem)  # An earlier swap was cut short: the old copy is the one to keep.
            else:
                shutil.rmtree(leftover, ignore_errors=True)


def finish_install(data, staging, program_folder, databases, release, report, cancelled):
    """Check the staged seconv runs, then (and only then) put it and the staged databases in Subtext's data folder.
    `databases` is [(file name, staged path)]. Returns what was installed."""
    root = nocr_root(data)
    version = ""
    if program_folder:
        report(t("Checking that seconv runs"), 0.92)
        found = find_seconv(program_folder)
        version = check_seconv(found)
    if cancelled.is_set():
        raise Cancelled()
    report(t("Installing"), 0.97)
    for name, staged in databases:
        if not Path(staged).is_file() or Path(staged).stat().st_size == 0:
            raise InstallError(t("{name} is empty. Nothing was changed.", name=name))
    if program_folder:
        swap_folder(program_folder, root / "seconv")
    for name, staged in databases:
        os.replace(staged, root / name)
    record = install_record(data)
    if program_folder:
        record["release"] = release or ""
        record["seconvVersion"] = version
    if databases:
        record["database"] = databases[-1][0]
    record["installedAt"] = int(time.time())
    temporary = root / "installed.json.new"
    temporary.write_text(json.dumps(record), encoding="utf-8")
    os.replace(temporary, root / "installed.json")
    report(t("Installed"), 1)
    return {"seconv": bool(program_folder), "seconvVersion": version, "release": release or "",
            "databases": [name for name, _ in databases], "program": installed_seconv(data)}


def new_staging(data, root=None):
    root = Path(root) if root else nocr_root(data)
    root.mkdir(parents=True, exist_ok=True)
    clear_staging(root)
    return Path(tempfile.mkdtemp(prefix=STAGING, dir=root))


def download_file(get, url, target, size, checks, cancelled, progress):
    """Download `url` into `target`, checking its size against `size` (when known) and its hashes against `checks`
    ({"sha256": hex} or {"sha1": hex} of what the hash covers). `progress(bytes_so_far, total)`."""
    response = fetch(get, url, stream=True)
    total = size or int(response.headers.get("Content-Length") or 0)
    hashes = {name: hashlib.new(name, (b"blob %d\0" % size) if name == "sha1" else b"") for name in checks}
    written = 0
    try:
        with open(target, "wb") as out:
            for chunk in response.iter_content(1 << 16):
                if cancelled.is_set():
                    raise Cancelled()
                out.write(chunk)
                written += len(chunk)
                for digest in hashes.values():
                    digest.update(chunk)
                progress(written, total)
    except OSError as error:
        raise InstallError(t("The download stopped before it was finished. Check the internet connection and try again.")) from error
    finally:
        response.close()
    name = url.rsplit("/", 1)[-1]
    if size and written != size:
        raise InstallError(t("The download of {name} is incomplete or damaged ({written} of {size} bytes). Nothing was changed.", name=name, written=written, size=size))
    if not written:
        raise InstallError(t("The download of {name} was empty. Nothing was changed.", name=name))
    for algorithm, wanted in checks.items():
        if hashes[algorithm].hexdigest().lower() != str(wanted).lower():
            raise InstallError(t("The download of {name} failed its checksum, so it was not installed. Try again.", name=name))


def megabytes(count):
    return f"{count / 1048576:.0f}"


def install_online(data, seconv, database, cancelled, report, get=None, platform=None, machine=None):
    """Download and install SeConv (when `seconv`) and the nOCR database named `database` (such as "Latin", or "" for
    none) into Subtext's data folder. Nothing already installed is touched until what was downloaded has been checked
    and seconv runs. `report(text, fraction)` shows progress."""
    get = get or http_get
    seconv_download(platform, machine)
    staging, program_folder, databases, release = new_staging(data), None, [], ""
    try:
        if seconv:
            report(t("Looking for the latest SeConv"), 0.02)
            found, asset = find_seconv_release(get, platform, machine)
            release = str(found.get("tag_name") or found.get("name") or "")
            name, size = asset["name"], int(asset.get("size") or 0)
            digest = str(asset.get("digest") or "")
            checks = {"sha256": digest.split(":", 1)[1]} if digest.lower().startswith("sha256:") and len(digest) > 7 else {}
            archive = staging / name
            weight = 0.75 if database else 0.85

            def progress(done, total):
                report(t("Downloading {name} · {done} of {total} MB", name=name, done=megabytes(done), total=megabytes(total or size)),
                       0.05 + weight * (done / (total or size or done or 1)))

            download_file(get, asset["browser_download_url"], archive, size, checks, cancelled, progress)
            report(t("Unpacking SeConv"), 0.05 + weight + 0.02)
            program_folder = stage_archive(archive, staging, cancelled)
            archive.unlink()
        if database:
            file = f"{database}.nocr" if not database.endswith(".nocr") else database
            if not DATABASE_NAME.match(file):
                raise InstallError(t("{name} is not the name of an nOCR database.", name=file))
            report(t("Downloading {name}", name=file), 0.83)
            size, checks = 0, {}
            try:
                entry = next((entry for entry in list_databases(get) if entry["file"] == file), None)
            except InstallError:
                entry = None
            if entry and entry["size"]:
                size = entry["size"]
                checks = {"sha1": entry["sha"]} if entry["sha"] else {}
            staged = staging / file
            download_file(get, OCR_RAW + file, staged, size, checks, cancelled, lambda done, total: None)
            if staged.read_bytes()[:64].lstrip().lower().startswith((b"<!doctype", b"<html")):
                raise InstallError(t("What GitHub sent for {name} is a web page, not a database. Nothing was changed.", name=file))
            databases.append((file, staged))
        return finish_install(data, staging, program_folder, databases, release, report, cancelled)
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def install_files(data, paths, cancelled, report, platform=None, machine=None, companions=True):
    """Install what the user downloaded: a SeConv archive (.zip or .tar.gz), an unpacked seconv program, and/or .nocr
    files. With `companions`, the file the other kind would be named beside one chosen, in the same folder, is
    installed too, where Subtext has none yet."""
    data = Path(data)
    paths = [Path(path).expanduser() for path in paths]
    if not paths:
        raise InstallError(t("No file was chosen."))
    for path in paths:
        if not path.is_file():
            raise InstallError(t("{name} was not found.", name=path))
    if companions:
        beside = paths[0].parent
        try:
            have = downloads_found(platform, machine, [beside])
        except OSError:
            have = {"seconv": "", "databases": []}
        kinds = {classify_file(path) for path in paths}
        if not ({"seconv", "archive"} & kinds) and have["seconv"] and not installed_seconv(data):
            paths.append(Path(have["seconv"]))
        if "database" not in kinds and have["databases"] and not installed_databases(data):
            paths.append(Path(have["databases"][0]))
    staging, program_folder, databases = new_staging(data), None, []
    try:
        for number, path in enumerate(paths):
            kind = classify_file(path)
            report(t("Reading {name}", name=path.name), 0.1 + 0.6 * number / len(paths))
            if kind == "database":
                if path.stat().st_size == 0:
                    raise InstallError(t("{name} is empty.", name=path.name))
                staged = staging / path.name
                shutil.copy2(path, staged)
                databases.append((path.name, staged))
            elif program_folder:
                raise InstallError(t("Choose one SeConv file at a time. A second one was left alone."))
            elif kind == "archive":
                found = SECONV_ASSET.match(re.sub(r"[ _-]?\(\d+\)(?=\.)", "", path.name))
                mine = seconv_download(platform, machine)
                if found and (found.group(1).lower(), found.group(2).lower()) != (mine[0].lower(), mine[1].lower()):
                    raise InstallError(t("{name} is SeConv for another system. This computer needs {needed}.", name=path.name, needed=seconv_asset_name(platform, machine)))
                program_folder = stage_archive(path, staging, cancelled)
            else:
                program_folder = stage_program(path, staging)
        return finish_install(data, staging, program_folder, databases, "", report, cancelled)
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def classify_file(path):
    """"database", "archive" (a SeConv .zip or .tar.gz), or "seconv" (the program itself), else an InstallError."""
    path = Path(path)
    if path.suffix.lower() == ".nocr":
        return "database"
    try:
        if zipfile.is_zipfile(path) or tarfile.is_tarfile(path):
            return "archive"
    except (OSError, tarfile.TarError):
        pass
    if path.stem.lower() == "seconv" or path.name.lower() == "seconv":
        return "seconv"
    raise InstallError(t("Subtext can't tell what {name} is. Choose the SeConv .zip or .tar.gz, the seconv program, or a .nocr file.",
                 name=path.name))


def check_for_update(data, get=None, platform=None, machine=None):
    """{"latest", "installed", "newer"}: the newest SeConv release against the seconv installed in Subtext's folder."""
    found, _asset = find_seconv_release(get or http_get, platform, machine)
    latest = str(found.get("tag_name") or found.get("name") or "")
    installed = install_record(data).get("seconvVersion") or (seconv_version(installed_seconv(data)) if installed_seconv(data) else "")
    return {"latest": re.sub(r"^v", "", latest), "installed": installed,
            "newer": bool(version_numbers(latest)) and version_numbers(latest) > version_numbers(installed)}


def database_list(data, in_use=""):
    """[{"name", "path", "size", "own", "inUse"}]: the nOCR databases in Subtext's folder, those Subtext downloaded and the
    user's own, with the one being read with (`in_use`, a path) marked."""
    if not data:
        return []
    own = set(install_record(data).get("own") or [])
    found = []
    for name in installed_databases(data):
        path = nocr_root(data) / name
        found.append({"name": name, "path": str(path), "size": path.stat().st_size, "own": name in own,
                      "inUse": bool(in_use) and str(path) == str(in_use)})
    return found


def save_install_record(data, record):
    root = nocr_root(data)
    root.mkdir(parents=True, exist_ok=True)
    record["installedAt"] = int(time.time())
    temporary = root / "installed.json.new"
    temporary.write_text(json.dumps(record), encoding="utf-8")
    os.replace(temporary, root / "installed.json")


def add_own_databases(data, paths, cancelled, report):
    """Copy the user's own nOCR databases (.nocr files, such as ones trained in Subtitle Edit's desktop app) into Subtext's nOCR
    folder, as they are. They are listed as the user's own, and none becomes the database in use until it is chosen. A file
    with the name of one Subtext downloaded is refused, so a download is never replaced by accident."""
    paths = [Path(path).expanduser() for path in paths or []]
    if not paths:
        raise InstallError(t("No file was chosen."))
    record = install_record(data)
    own = set(record.get("own") or [])
    for path in paths:
        if not path.is_file():
            raise InstallError(t("{name} was not found.", name=path))
        if path.suffix.lower() != ".nocr":
            raise InstallError(t("{name} is not an nOCR database. Choose a .nocr file.", name=path.name))
        if not DATABASE_NAME.match(path.name):
            raise InstallError(t("{name} is not the name of an nOCR database. Use letters, digits, - and _.", name=path.name))
        if (nocr_root(data) / path.name).exists() and path.name not in own:
            raise InstallError(t("{name} is already installed from Subtitle Edit. Rename your file, such as MyFilm.nocr, and add it again.", name=path.name))
    previous = record.get("database")
    done = install_files(data, paths, cancelled, report, companions=False)
    record = install_record(data)
    if previous:
        record["database"] = previous
    else:
        record.pop("database", None)
    record["own"] = sorted(own | {path.name for path in paths})
    save_install_record(data, record)
    return {"databases": done["databases"]}


def remove_databases(data, names):
    """Delete nOCR databases from Subtext's own folder, and only from there."""
    record, removed = install_record(data), []
    for name in names or []:
        if not DATABASE_NAME.match(str(name)):
            raise InstallError(t("{name} is not the name of an nOCR database.", name=name))
        path = nocr_root(data) / name
        if path.is_file():
            try:
                path.unlink()
            except OSError as error:
                raise InstallError(t("Could not remove {name} ({error}).", name=name, error=error)) from error
            removed.append(name)
        record["own"] = [entry for entry in record.get("own") or [] if entry != name]
        if record.get("database") == name:
            record.pop("database")
    if removed or record:
        save_install_record(data, record)
    return {"removed": removed}


# Tesseract: its language data in Subtext's own folder, and the program itself for each system.

TESSDATA_REPOS = {"fast": "tesseract-ocr/tessdata_fast", "best": "tesseract-ocr/tessdata_best"}
LANGUAGE_FILE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*\.traineddata$")
LANGUAGE_CODE = re.compile(r"^(?:script/)?[A-Za-z][A-Za-z0-9_]*$")
UB_GITHUB = "https://api.github.com/repos/UB-Mannheim/tesseract"
UB_SITE = "https://digi.bib.uni-mannheim.de/tesseract/"
UB_ASSET = re.compile(r"^tesseract-ocr-w64-setup-v?(\d+(?:\.\d+)+)\.exe$", re.IGNORECASE)
INSTALLER_FILE = re.compile(r"^tesseract-ocr-w64-setup-v?(\d+(?:\.\d+)+)(?:[ _-]?\(\d+\))?\.exe$", re.IGNORECASE)
TESSERACT_GUIDE = "https://tesseract-ocr.github.io/tessdoc/Installation.html"
INSTALLER_LIMIT = 15 * 60  # Seconds the Windows installer is given.

# Tesseract's language codes, in English; the window shows them translated, with the code beside.
LANGUAGE_NAMES = {
    "afr": "Afrikaans", "amh": "Amharic", "ara": "Arabic", "asm": "Assamese", "aze": "Azerbaijani",
    "aze_cyrl": "Azerbaijani (Cyrillic)", "bel": "Belarusian", "ben": "Bengali", "bod": "Tibetan", "bos": "Bosnian",
    "bre": "Breton", "bul": "Bulgarian", "cat": "Catalan", "ceb": "Cebuano", "ces": "Czech",
    "chi_sim": "Chinese (Simplified)", "chi_sim_vert": "Chinese (Simplified, vertical)",
    "chi_tra": "Chinese (Traditional)", "chi_tra_vert": "Chinese (Traditional, vertical)", "chr": "Cherokee",
    "cos": "Corsican", "cym": "Welsh", "dan": "Danish", "deu": "German", "deu_latf": "German (Fraktur)",
    "div": "Dhivehi", "dzo": "Dzongkha", "ell": "Greek", "eng": "English", "enm": "Middle English",
    "epo": "Esperanto", "equ": "Math and equations", "est": "Estonian", "eus": "Basque", "fao": "Faroese",
    "fas": "Persian", "fil": "Filipino", "fin": "Finnish", "fra": "French", "frm": "Middle French",
    "fry": "Western Frisian", "gla": "Scottish Gaelic", "gle": "Irish", "glg": "Galician", "grc": "Ancient Greek",
    "guj": "Gujarati", "hat": "Haitian Creole", "heb": "Hebrew", "hin": "Hindi", "hrv": "Croatian",
    "hun": "Hungarian", "hye": "Armenian", "iku": "Inuktitut", "ind": "Indonesian", "isl": "Icelandic",
    "ita": "Italian", "ita_old": "Italian (old)", "jav": "Javanese", "jpn": "Japanese",
    "jpn_vert": "Japanese (vertical)", "kan": "Kannada", "kat": "Georgian", "kat_old": "Georgian (old)",
    "kaz": "Kazakh", "khm": "Khmer", "kir": "Kyrgyz", "kmr": "Kurdish (Kurmanji)", "kor": "Korean",
    "kor_vert": "Korean (vertical)", "lao": "Lao", "lat": "Latin", "lav": "Latvian", "lit": "Lithuanian",
    "ltz": "Luxembourgish", "mal": "Malayalam", "mar": "Marathi", "mkd": "Macedonian", "mlt": "Maltese",
    "mon": "Mongolian", "mri": "Maori", "msa": "Malay", "mya": "Burmese", "nep": "Nepali", "nld": "Dutch",
    "nor": "Norwegian", "oci": "Occitan", "ori": "Odia", "osd": "Orientation and script detection", "pan": "Punjabi",
    "pol": "Polish", "por": "Portuguese", "pus": "Pashto", "que": "Quechua", "ron": "Romanian", "rus": "Russian",
    "san": "Sanskrit", "sin": "Sinhala", "slk": "Slovak", "slv": "Slovenian", "snd": "Sindhi", "spa": "Spanish",
    "spa_old": "Spanish (old)", "sqi": "Albanian", "srp": "Serbian", "srp_latn": "Serbian (Latin)",
    "sun": "Sundanese", "swa": "Swahili", "swe": "Swedish", "syr": "Syriac", "tam": "Tamil", "tat": "Tatar",
    "tel": "Telugu", "tgk": "Tajik", "tha": "Thai", "tir": "Tigrinya", "ton": "Tongan", "tur": "Turkish",
    "uig": "Uyghur", "ukr": "Ukrainian", "urd": "Urdu", "uzb": "Uzbek", "uzb_cyrl": "Uzbek (Cyrillic)",
    "vie": "Vietnamese", "yid": "Yiddish", "yor": "Yoruba",
}


def language_name(code):
    """A language's name for people, such as "French" for fra, a script's such as "Latin script" for script/Latin, else the code."""
    if code.startswith("script/"):
        return t("{name} script", name=code[7:].replace("_", " "))
    name = LANGUAGE_NAMES.get(code)
    return t(name) if name else code


def tesseract_root(data):
    return Path(data) / "tesseract"


def tessdata_folder(data):
    """Subtext's own tessdata folder, which Tesseract reads with --tessdata-dir."""
    return tesseract_root(data) / "tessdata"


def tess_record(data):
    try:
        record = json.loads((tesseract_root(data) / "installed.json").read_text(encoding="utf-8"))
        return record if isinstance(record, dict) else {}
    except (OSError, ValueError):
        return {}


def save_tess_record(data, record):
    root = tesseract_root(data)
    root.mkdir(parents=True, exist_ok=True)
    record["installedAt"] = int(time.time())
    temporary = root / "installed.json.new"
    temporary.write_text(json.dumps(record), encoding="utf-8")
    os.replace(temporary, root / "installed.json")


def language_path(data, code):
    """Where language `code` ("fra", "script/Latin") is kept in Subtext's tessdata folder, or None for a code that isn't one."""
    if not LANGUAGE_CODE.match(str(code)):
        return None
    return tessdata_folder(data) / f"{code}.traineddata"


def tessdata_for(data, language):
    """Subtext's tessdata folder when it has `language`, to pass as --tessdata-dir; else "" and Tesseract looks where it always does.
    For several languages joined with +, the folder only when it has every one of them (see merge_tessdata for a mix)."""
    parts = str(language or "").split("+")
    paths = [language_path(data, part) if data and part else None for part in parts]
    return str(tessdata_folder(data)) if paths and all(path and path.is_file() for path in paths) else ""


def mixed_languages(data, language):
    """Whether `language` (several joined with +) is partly in Subtext's tessdata folder and partly not."""
    parts = str(language or "").split("+")
    if len(parts) < 2 or not data:
        return False
    here = [bool((path := language_path(data, part)) and path.is_file()) for part in parts]
    return any(here) and not all(here)


def system_tessdata(tesseract):
    """The folder Tesseract keeps its own language data in, from the first line of --list-langs, or ""."""
    try:
        listed = subprocess.run([tesseract, "--list-langs"], capture_output=True, text=True, timeout=10, **HIDDEN)
    except (OSError, subprocess.SubprocessError):
        return ""
    found = re.search(r'languages in "([^"]+)"', listed.stdout + listed.stderr)
    return found.group(1) if found else ""


def merge_tessdata(data, language, tesseract, target):
    """A folder at `target` holding every language of `language` (joined with +), those Subtext has from its own folder and the
    rest from Tesseract's, so one --tessdata-dir reads them together. Files are linked, or copied where links aren't allowed."""
    target = Path(target)
    target.mkdir(parents=True, exist_ok=True)
    system = system_tessdata(tesseract)
    for part in language.split("+"):
        own = language_path(data, part)
        source = own if own and own.is_file() else (Path(system) / f"{part}.traineddata" if system else None)
        if not source or not source.is_file():
            raise RuntimeError(t("The language data for {name} was not found.", name=part))
        link = target / f"{part}.traineddata"
        link.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.symlink(source, link)
        except (OSError, NotImplementedError):
            shutil.copy2(source, link)
    return str(target)


def blob_sha(path):
    """The git blob SHA-1 of a file, which is the checksum GitHub lists for it."""
    path = Path(path)
    digest = hashlib.sha1(b"blob %d\0" % path.stat().st_size)
    with open(path, "rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def tess_installed(data):
    """[{"code", "name", "size", "quality"}]: the languages in Subtext's tessdata folder, languages before scripts."""
    folder = tessdata_folder(data) if data else None
    if not folder or not folder.is_dir():
        return []
    record = tess_record(data).get("languages") or {}
    found = []
    for path in sorted(folder.glob("*.traineddata")) + sorted((folder / "script").glob("*.traineddata")):
        if path.is_file() and LANGUAGE_FILE.match(path.name):
            code = ("script/" if path.parent.name == "script" else "") + path.name[:-12]
            found.append({"code": code, "name": language_name(code), "size": path.stat().st_size,
                          "quality": (record.get(code) or {}).get("quality", ""), "own": bool((record.get(code) or {}).get("own"))})
    return sorted(found, key=lambda entry: (entry["code"].startswith("script/"), entry["name"].lower()))


def tessdata_listing(get, quality):
    """[{"code", "name", "path", "size", "sha", "script"}]: the languages of tessdata_fast or tessdata_best (`quality` "fast"
    or "best") and its script/ folder, as GitHub lists them, languages first, each by name."""
    repo = TESSDATA_REPOS.get(quality)
    if not repo:
        raise InstallError(t("{name} is not a choice. Choose Fast or Best.", name=quality))
    found = []
    for folder, prefix in (("", ""), ("/script", "script/")):
        try:
            listed = github_json(get, f"https://api.github.com/repos/{repo}/contents{folder}")
        except InstallError:
            if not folder:
                raise
            continue  # The scripts are a bonus: the languages are listed without them.
        for entry in listed if isinstance(listed, list) else []:
            if isinstance(entry, dict) and entry.get("type") == "file" and LANGUAGE_FILE.match(str(entry.get("name", ""))):
                code = prefix + entry["name"][:-12]
                found.append({"code": code, "name": language_name(code), "path": prefix + entry["name"], "size": int(entry.get("size") or 0),
                              "sha": entry.get("sha", ""), "script": bool(prefix)})
    if not found:
        raise InstallError(t("GitHub's list of languages was empty. Try again later."))
    return sorted(found, key=lambda entry: (entry["script"], entry["name"].lower()))


def wanted_languages(default, fallback):
    """The languages worth installing first: MediaFlo's default subtitle language, Subtext's fallback language ("mediaflo"
    follows MediaFlo's), and osd, which tells Tesseract which way a picture is turned; English where neither is set."""
    first = ocr_language(default)
    if fallback in ("", "mediaflo", None):
        second = first
    else:
        second = fallback if LANGUAGE_CODE.match(str(fallback)) else ocr_language(fallback)
    found = []
    for code in (first, second or "", "osd"):
        if code and code not in found:
            found.append(code)
    return found if len(found) > 1 or "osd" not in found else ["eng", "osd"]


def language_choices(get, quality, data, default="", fallback=""):
    """What the language picker shows: the languages of the chosen set, which of them Subtext has, and which to tick first."""
    listing = tessdata_listing(get or http_get, quality)
    have = {entry["code"] for entry in tess_installed(data)}
    codes = {entry["code"] for entry in listing}
    for entry in listing:
        entry["installed"] = entry["code"] in have
    return {"quality": quality, "languages": listing,
            "preselected": [code for code in wanted_languages(default, fallback) if code in codes and code not in have]}


def install_languages(data, codes, quality, cancelled, report, get=None):
    """Download language data into Subtext's tessdata folder, each file checked by size and git SHA before any is put in
    place, so a bad download changes nothing. `report(text, fraction)` shows progress."""
    get = get or http_get
    codes = list(dict.fromkeys(str(code) for code in codes or []))
    if not codes:
        raise InstallError(t("Choose at least one language."))
    for code in codes:
        if not LANGUAGE_CODE.match(code):
            raise InstallError(t("{name} is not the name of a language.", name=code))
    report(t("Looking up the languages"), 0.02)
    listing = {entry["code"]: entry for entry in tessdata_listing(get, quality)}
    for code in codes:
        if code not in listing:
            raise InstallError(t("There is no language called {name} in the {quality} set.", name=code, quality=quality))
    repo, root = TESSDATA_REPOS[quality], tesseract_root(data)
    total = sum(listing[code]["size"] for code in codes) or 1
    staging, staged, before = new_staging(data, root), [], 0
    try:
        for code in codes:
            entry = listing[code]
            target = staging / (code.replace("/", "__") + ".traineddata")

            def progress(done, size, entry=entry, before=before):
                report(t("Downloading {name} · {done} of {total} MB", name=entry["path"], done=megabytes(done), total=megabytes(size or entry["size"])),
                       0.05 + 0.88 * (before + done) / total)

            download_file(get, f"https://github.com/{repo}/raw/main/{entry['path']}", target, entry["size"],
                          {"sha1": entry["sha"]} if entry["sha"] else {}, cancelled, progress)
            if target.read_bytes()[:64].lstrip().lower().startswith((b"<!doctype", b"<html")):
                raise InstallError(t("What GitHub sent for {name} is a web page, not language data. Nothing was changed.", name=entry["path"]))
            staged.append((code, target, entry))
            before += entry["size"]
        if cancelled.is_set():
            raise Cancelled()
        report(t("Installing"), 0.96)
        record = tess_record(data)
        record.setdefault("languages", {})
        for code, target, entry in staged:
            final = language_path(data, code)
            final.parent.mkdir(parents=True, exist_ok=True)
            os.replace(target, final)
            record["languages"][code] = {"sha": entry["sha"], "size": entry["size"], "quality": quality}
        record["quality"] = quality
        save_tess_record(data, record)
        report(t("Installed"), 1)
        return {"languages": [code for code, _, _ in staged], "quality": quality}
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def remove_languages(data, codes):
    """Delete language data from Subtext's tessdata folder. Languages from the system's packages are never touched."""
    record, removed = tess_record(data), []
    for code in codes or []:
        path = language_path(data, code)
        if path is None:
            raise InstallError(t("{name} is not the name of a language.", name=code))
        if path.is_file():
            try:
                path.unlink()
            except OSError as error:
                raise InstallError(t("Could not remove {name} ({error}).", name=code, error=error)) from error
            removed.append(code)
        (record.get("languages") or {}).pop(code, None)
    if removed or record:
        save_tess_record(data, record)
    return {"removed": removed}


def check_languages(data, get=None, quality="fast"):
    """{"checked", "outdated": [codes], "unknown": [codes]}: Subtext's language files against GitHub's, by git SHA. A file
    installed by hand is current when it matches either set."""
    installed = tess_installed(data)
    if not installed:
        return {"checked": 0, "outdated": [], "unknown": []}
    get, listings, outdated, unknown = get or http_get, {}, [], []
    for entry in installed:
        sets = [entry["quality"]] if entry["quality"] in TESSDATA_REPOS else list(TESSDATA_REPOS)
        local = blob_sha(language_path(data, entry["code"]))
        current, known = False, False
        for each in sets:
            if each not in listings:
                listings[each] = {item["code"]: item for item in tessdata_listing(get, each)}
            item = listings[each].get(entry["code"])
            known = known or item is not None
            current = current or bool(item and item["sha"] == local)
        if not known:
            unknown.append(entry["code"])
        elif not current:
            outdated.append(entry["code"])
    return {"checked": len(installed), "outdated": outdated, "unknown": unknown}


def add_own_languages(data, paths, cancelled, report):
    """Copy the user's own Tesseract language data (.traineddata files, such as a fine-tuned model) into Subtext's tessdata
    folder, as they are, and list them as the user's own. A file with the name of language data Subtext downloaded is refused,
    so a download is never replaced by accident; one the user added before is replaced."""
    paths = [Path(path).expanduser() for path in paths or []]
    if not paths:
        raise InstallError(t("No file was chosen."))
    record = tess_record(data).get("languages") or {}
    for path in paths:
        if path.suffix.lower() != ".traineddata":
            raise InstallError(t("{name} is not Tesseract language data. Choose a .traineddata file.", name=path.name))
        if LANGUAGE_FILE.match(path.name):
            code = ("script/" if path.name[0].isupper() else "") + path.name[:-12]
            existing = language_path(data, code)
            if existing and existing.is_file() and not (record.get(code) or {}).get("own") and (record.get(code) or {}).get("quality"):
                raise InstallError(t("{name} is already installed from tessdata. Rename your file, such as {code}_custom.traineddata, and add it again.",
                                     name=path.name, code=path.name[:-12]))
    return install_tess_files(data, paths, cancelled, report, own=True)


def parse_language_rules(text, installed):
    """({language: what to read it with}, [problems]) from the "Tesseract languages" setting: entries separated by commas or
    spaces, each Tesseract's own + syntax such as eng+eng_custom, optionally with the language it is for first, eng=eng+mine.
    Without one, an entry is for the language its first name starts with, before any underscore (eng_custom is for eng). Every name
    must be one of the `installed` languages."""
    rules, problems = {}, []
    for entry in re.split(r"[,\s;]+", str(text or "").strip()):
        if not entry:
            continue
        target, _, spec = entry.rpartition("=") if "=" in entry else ("", "", entry)
        names = spec.split("+")
        bad = [name for name in names if not LANGUAGE_CODE.match(name)]
        missing = [name for name in names if name not in bad and installed and name not in installed]
        if bad or not spec:
            problems.append(t("{name} is not a language name. Write names joined with +, such as eng+eng_custom.", name=entry))
        elif missing:
            problems.append(t("{names} isn't installed.", names=", ".join(missing)))
        else:
            rules[target or names[0].split("_")[0]] = spec
    return rules, problems


# The Tesseract program. Windows: UB Mannheim's installer. macOS: Homebrew. Linux: the distribution's package manager,
# whose command Subtext shows.

LINUX_FAMILIES = {
    "arch": {"ids": {"arch", "manjaro", "endeavouros", "cachyos", "garuda", "arcolinux", "artix", "archarm", "archcraft"},
             "command": "sudo pacman -S tesseract tesseract-data-eng", "language": "tesseract-data-{code}"},
    "debian": {"ids": {"debian", "ubuntu", "linuxmint", "pop", "raspbian", "elementary", "zorin", "kali", "neon", "lmde", "devuan"},
               "command": "sudo apt install tesseract-ocr", "language": "tesseract-ocr-{code}"},
    "fedora": {"ids": {"fedora", "rhel", "centos", "rocky", "almalinux", "ol", "nobara", "amzn"},
               "command": "sudo dnf install tesseract", "language": "tesseract-langpack-{code}"},
    "suse": {"ids": {"suse", "sles", "sled"}, "command": "sudo zypper install tesseract-ocr", "language": ""},
    "alpine": {"ids": {"alpine", "postmarketos"}, "command": "sudo apk add tesseract-ocr", "language": "tesseract-ocr-data-{code}"},
}
# Systems whose programs live apart from the system, where the usual package command may not apply.
SEALED_IDS = {"bazzite", "bluefin", "aurora", "silverblue", "kinoite", "nixos", "steamos", "blendos"}
SEALED_VARIANTS = {"silverblue", "kinoite", "sericea", "onyx", "coreos", "microos"}


def read_os_release(path="/etc/os-release"):
    found = {}
    try:
        text = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return found
    for line in text.splitlines():
        key, _, value = line.partition("=")
        if key and not key.startswith("#") and _:
            found[key.strip()] = value.strip().strip('"').strip("'")
    return found


def linux_distribution(release=None):
    """{"id", "name", "family", "command", "language"}: the Linux distribution from /etc/os-release (`release` is its text as
    a dict), the family of package manager it uses by its ID or else its ID_LIKE, and the command that installs Tesseract.
    Family "" (command "") is for a system Subtext doesn't know."""
    release = read_os_release() if release is None else release
    ident = str(release.get("ID", "")).lower()
    likes = str(release.get("ID_LIKE", "")).lower().split()
    name = release.get("PRETTY_NAME") or release.get("NAME") or ident
    sealed = ident in SEALED_IDS or str(release.get("VARIANT_ID", "")).lower() in SEALED_VARIANTS
    family = ""
    for each in [ident] + likes:
        for key, info in LINUX_FAMILIES.items():
            if each in info["ids"] or (key == "suse" and each.startswith("opensuse")):
                family = key
                break
        if family:
            break
    if sealed or not family:
        return {"id": ident, "name": name, "family": "", "command": "", "language": "", "sealed": sealed}
    info = LINUX_FAMILIES[family]
    return {"id": ident, "name": name, "family": family, "command": info["command"], "language": info["language"], "sealed": False}


def brew_program():
    """Homebrew's brew, on PATH or where it installs itself, or ""."""
    found = shutil.which("brew")
    if found:
        return found
    for candidate in ("/opt/homebrew/bin/brew", "/usr/local/bin/brew"):
        if Path(candidate).is_file():
            return candidate
    return ""


def system_name(platform=None):
    platform = platform or sys.platform
    return "windows" if platform == "win32" else "macos" if platform == "darwin" else "linux"


def windows_install_folder(env=None):
    """Where Subtext installs Tesseract on Windows: %LocalAppData%\\Programs\\Tesseract-OCR, which needs no administrator."""
    env = os.environ if env is None else env
    base = env.get("LocalAppData") or str(Path.home() / "AppData" / "Local")
    return str(Path(base) / "Programs" / "Tesseract-OCR")


def installer_target(current, env=None):
    """(folder, all_users): where the UB Mannheim installer should put Tesseract. A copy already installed by it is
    updated where it is, for all users when it is under Program Files; otherwise the per-user folder."""
    env = os.environ if env is None else env
    if current:
        folder = Path(current).parent
        if folder.name.lower() == "tesseract-ocr":
            shared = [env.get(name) for name in ("ProgramFiles", "ProgramFiles(x86)", "ProgramW6432")]
            inside = any(base and str(folder).lower().startswith(str(base).lower()) for base in shared)
            return str(folder), inside
    return windows_install_folder(env), False


def installer_command(installer, folder, all_users=False):
    """The command line that installs the UB Mannheim (NSIS) installer silently into `folder`, as one string. The folder
    comes last and has no quotes: NSIS reads /D= to the end of the line, and quotes would end up in the path."""
    return f'"{installer}" /S {"/AllUsers" if all_users else "/CurrentUser"} /D={folder}'


def find_installer(get):
    """[{"version", "name", "url", "size", "source"}]: the Windows installers to try, best first. The newest on UB Mannheim's
    own site comes first where it is newer than GitHub's release, then GitHub's, which also says its size."""
    candidates = []
    try:
        release = github_json(get, f"{UB_GITHUB}/releases/latest")
        for asset in release.get("assets") or [] if isinstance(release, dict) else []:
            found = UB_ASSET.match(str(asset.get("name", "")))
            if found:
                candidates.append({"version": found.group(1), "name": asset["name"], "url": asset["browser_download_url"],
                                   "size": int(asset.get("size") or 0), "source": "GitHub"})
    except InstallError as error:
        github_error = error
    else:
        github_error = None
    site = []
    try:
        response = fetch(get, UB_SITE)
        try:
            page = response.text
        finally:
            response.close()
        for name in dict.fromkeys(re.findall(r'href="(tesseract-ocr-w64-setup-[^"]+\.exe)"', page)):
            found = UB_ASSET.match(name)
            if found:
                site.append({"version": found.group(1), "name": name, "url": UB_SITE + name, "size": 0, "source": "Mannheim"})
    except (InstallError, AttributeError):
        pass
    best_github = max(candidates, key=lambda entry: version_numbers(entry["version"]), default=None)
    best_site = max(site, key=lambda entry: version_numbers(entry["version"]), default=None)
    ordered = []
    if best_site and (not best_github or version_numbers(best_site["version"]) > version_numbers(best_github["version"])):
        ordered.append(best_site)
    if best_github:
        ordered.append(best_github)
    if not ordered:
        if github_error:
            raise github_error
        raise InstallError(t("Neither GitHub nor UB Mannheim has a Tesseract installer for Windows. Look on the Tesseract for Windows page."))
    return ordered


def authenticode_status(path, platform=None):
    """The Authenticode status PowerShell gives a file ("Valid", "NotSigned", "HashMismatch", ...), or "" when it can't ask."""
    if (platform or sys.platform) != "win32":
        return ""
    quoted = str(path).replace("'", "''")
    try:
        said = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                               f"(Get-AuthenticodeSignature -LiteralPath '{quoted}').Status"],
                              capture_output=True, text=True, timeout=60, **HIDDEN).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""
    return said.splitlines()[-1].strip() if said else ""


def check_signature(path, platform=None):
    """Refuse an installer whose signature is broken or not trusted. One that isn't signed at all (UB Mannheim's releases
    were not signed up to 5.4.0) passes on its size and GitHub's HTTPS alone, as does one PowerShell can't check."""
    status = authenticode_status(path, platform)
    if status not in ("", "Valid", "NotSigned"):
        raise InstallError(t("The Tesseract installer's digital signature is not valid ({status}), so it was not run. Nothing was changed.", status=status))
    return status


def run_installer(command, cancelled, report, platform=None):
    """Run the installer's command line and wait for it. Stop works until it has started, not after: a half-run installer
    would leave a broken Tesseract."""
    if cancelled.is_set():
        raise Cancelled()
    report(t("Installing Tesseract. Windows may ask for permission."), None)
    try:
        process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **HIDDEN)
        code = process.wait(timeout=INSTALLER_LIMIT)
    except subprocess.TimeoutExpired:
        process.kill()
        raise InstallError(t("The Tesseract installer took too long and was stopped.")) from None
    except OSError as error:
        raise InstallError(t("The Tesseract installer could not start ({error}). If Windows asked for permission, say yes.", error=error)) from error
    if code != 0:
        raise InstallError(t("The Tesseract installer stopped with code {code}. If Windows asked for permission, click Install again and say yes.", code=code))


def tesseract_version(program_path):
    """Tesseract's version, such as "5.5.0" (UB Mannheim's builds say "5.4.0.20240606"), or ""."""
    try:
        said = subprocess.run([str(program_path), "--version"], capture_output=True, text=True, timeout=20, **HIDDEN)
    except (OSError, subprocess.SubprocessError):
        return ""
    found = re.search(r"tesseract\s+v?(\d+(?:\.\d+)+)", said.stdout + said.stderr, re.IGNORECASE)
    return found.group(1) if found else ""


def install_windows(installer, folder, all_users, cancelled, report, platform=None):
    """Check and run a UB Mannheim installer silently into `folder`, then check that tesseract.exe runs. Returns what was installed."""
    report(t("Checking the installer"), 0.9)
    status = check_signature(installer, platform)
    run_installer(installer_command(installer, folder, all_users), cancelled, report, platform)
    program_path = Path(folder) / "tesseract.exe"
    version = tesseract_version(program_path) if program_path.is_file() else ""
    if not version:
        raise InstallError(t("The installer finished, but Tesseract does not run from {folder}. If Windows asked for permission and you said no, click Install again and say yes.", folder=folder))
    report(t("Installed"), 1)
    return {"program": str(program_path), "version": version, "signature": status}


def install_tesseract_windows(data, current, cancelled, report, get=None, platform=None, env=None):
    """Download the newest UB Mannheim installer, check its size, and install it. Where the newest one on UB Mannheim's own
    site can't be downloaded, GitHub's release is tried."""
    get = get or http_get
    folder, all_users = installer_target(current, env)
    report(t("Looking for the latest Tesseract"), 0.02)
    tried = None
    staging = new_staging(data, tesseract_root(data))
    try:
        for candidate in find_installer(get):
            installer = staging / candidate["name"]

            def progress(done, total, candidate=candidate):
                report(t("Downloading {name} · {done} of {total} MB", name=candidate["name"], done=megabytes(done), total=megabytes(total or candidate["size"])),
                       0.05 + 0.8 * (done / (total or candidate["size"] or done or 1)))

            try:
                download_file(get, candidate["url"], installer, candidate["size"], {}, cancelled, progress)
            except InstallError as error:
                tried = error
                continue
            return {**install_windows(installer, folder, all_users, cancelled, report, platform), "release": candidate["version"]}
        raise tried or InstallError(t("No Tesseract installer was found."))
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def brew_command(brew, update=False):
    return [brew, "upgrade" if update else "install", "tesseract"]


def run_brew(command, cancelled, report):
    """Run a brew command in the background, showing each line it prints as progress, until it ends or Stop is clicked."""
    environment = {**os.environ, "HOMEBREW_NO_ENV_HINTS": "1"}
    try:
        run_cancellable(command, cancelled, environment, on_line=lambda line: report(re.sub(r"\x1b\[[0-9;]*m", "", line).strip()[:200], None))
    except RuntimeError as error:
        raise InstallError(t("Homebrew could not finish: {reason}", reason=str(error).split(": ", 1)[-1])) from None
    except OSError as error:
        raise InstallError(t("Homebrew could not start ({error}).", error=error)) from error


def install_tesseract_brew(cancelled, report, update=False, brew=None):
    brew = brew if brew is not None else brew_program()
    if not brew:
        raise InstallError(t("Homebrew was not found. Install it from brew.sh first."))
    report(t("Updating Tesseract with Homebrew") if update else t("Installing Tesseract with Homebrew"), None)
    run_brew(brew_command(brew, update), cancelled, report)
    found = program("tesseract")
    if not found:
        raise InstallError(t("Homebrew finished, but Tesseract was not found afterwards."))
    report(t("Installed"), 1)
    return {"program": found, "version": tesseract_version(found)}


def brew_outdated(brew):
    """{"latest", "installed", "newer"} from `brew outdated`: whether Homebrew has a newer Tesseract than the one installed."""
    try:
        said = subprocess.run([brew, "outdated", "--verbose", "tesseract"], capture_output=True, text=True, timeout=120,
                              env={**os.environ, "HOMEBREW_NO_ENV_HINTS": "1"}, **HIDDEN).stdout
    except (OSError, subprocess.SubprocessError):
        raise InstallError(t("Homebrew could not be asked about Tesseract.")) from None
    found = re.search(r"^tesseract\s+\(([^)]*)\)\s*<\s*(\S+)", said, re.MULTILINE)
    if found:
        return {"latest": found.group(2), "installed": found.group(1).split(",")[-1].strip(), "newer": True}
    return {"latest": "", "installed": "", "newer": bool(re.search(r"^tesseract\b", said, re.MULTILINE))}


def check_program(found, get=None, platform=None):
    """{"kind", "latest", "installed", "newer"} for the Tesseract program: on Windows the installed version against UB
    Mannheim's newest, on macOS Homebrew's say, and on Linux nothing, as the package manager keeps it current."""
    system = system_name(platform)
    if not found.get("tesseract"):
        return {"kind": "", "latest": "", "installed": "", "newer": False}
    if system == "windows":
        latest = find_installer(get or http_get)[0]["version"]
        installed = found.get("version", "")
        return {"kind": "windows", "latest": latest, "installed": installed,
                "newer": bool(version_numbers(latest)) and version_numbers(latest) > version_numbers(installed)}
    brew = brew_program() if system == "macos" else ""
    if brew:
        return {"kind": "brew", **brew_outdated(brew)}
    return {"kind": "", "latest": "", "installed": found.get("version", ""), "newer": False}


def tess_downloads(platform=None, folders=None):
    """{"installer": path, "languages": [paths]}: the UB Mannheim installer (on Windows) and the .traineddata files in the
    Downloads folder that Subtext doesn't have yet, newest installer first. A browser's "(1)" copy counts."""
    system = system_name(platform)
    installers, languages = [], {}
    for folder in downloads_folders() if folders is None else [Path(folder) for folder in folders]:
        try:
            entries = [entry for entry in folder.iterdir() if entry.is_file()]
        except OSError:
            continue
        for entry in entries:
            if system == "windows" and INSTALLER_FILE.match(entry.name):
                installers.append(entry)
            elif LANGUAGE_FILE.match(entry.name) and entry.stat().st_size > 0:
                languages.setdefault(entry.name, entry)
    installers.sort(key=lambda entry: entry.stat().st_mtime, reverse=True)
    return {"installer": str(installers[0]) if installers else "",
            "languages": [str(languages[key]) for key in sorted(languages, key=str.lower)][:12]}


def tess_state(data, found_program="", platform=None, release=None, downloads=None):
    """What the Tesseract settings need besides the tools: the system, how Tesseract gets installed on it, the Linux
    command, and what is waiting in Downloads."""
    system = system_name(platform)
    brew = brew_program() if system == "macos" else ""
    folder, _ = installer_target(found_program, None) if system == "windows" else ("", False)
    present = tess_downloads(platform) if downloads is None else downloads

    def have(path):
        placed = language_path(data, ("script/" if Path(path).name[0].isupper() else "") + Path(path).name[:-12]) if data else None
        return bool(placed and placed.is_file())

    return {"system": system, "brew": brew, "oneClick": system == "windows" or (system == "macos" and bool(brew)),
            "installFolder": folder, "guide": TESSERACT_GUIDE,
            "linux": linux_distribution(release) if system == "linux" else {},
            "tessdata": str(tessdata_folder(data)) if data else "",
            "downloads": {"installer": present["installer"], "languages": [path for path in present["languages"] if not have(path)]}}


def classify_tess_file(path):
    """"installer" (the UB Mannheim installer, .exe) or "language" (.traineddata), else an InstallError."""
    path = Path(path)
    if INSTALLER_FILE.match(path.name) or (path.suffix.lower() == ".exe" and "tesseract" in path.name.lower() and "setup" in path.name.lower()):
        return "installer"
    if path.suffix.lower() == ".traineddata":
        return "language"
    raise InstallError(t("Subtext can't tell what {name} is. Choose the Tesseract installer (.exe) or a .traineddata file.", name=path.name))


def install_tess_files(data, paths, cancelled, report, platform=None, current="", env=None, own=False):
    """Install what the user downloaded: the UB Mannheim installer (Windows) and/or .traineddata files, which go into
    Subtext's tessdata folder (a capitalised name such as Latin.traineddata is a script, so it goes in script/). With `own`, they
    are the user's own training and are listed as such."""
    paths = [Path(path).expanduser() for path in paths]
    if not paths:
        raise InstallError(t("No file was chosen."))
    for path in paths:
        if not path.is_file():
            raise InstallError(t("{name} was not found.", name=path))
    kinds = [classify_tess_file(path) for path in paths]
    if "installer" in kinds and system_name(platform) != "windows":
        raise InstallError(t("The Tesseract installer is for Windows."))
    if kinds.count("installer") > 1:
        raise InstallError(t("Choose one Tesseract installer at a time. A second one was left alone."))
    staging, staged = new_staging(data, tesseract_root(data)), []
    result = {"program": "", "version": "", "languages": []}
    try:
        for number, (path, kind) in enumerate(zip(paths, kinds)):
            report(t("Reading {name}", name=path.name), 0.1 + 0.4 * number / len(paths))
            if kind == "language":
                if not LANGUAGE_FILE.match(path.name):
                    raise InstallError(t("{name} is not the name of a language.", name=path.name))
                if path.stat().st_size == 0:
                    raise InstallError(t("{name} is empty.", name=path.name))
                copy = staging / path.name
                shutil.copy2(path, copy)
                staged.append((("script/" if path.name[0].isupper() else "") + path.name[:-12], copy))
        for path, kind in zip(paths, kinds):
            if kind == "installer":
                folder, all_users = installer_target(current, env)
                result.update(install_windows(path, folder, all_users, cancelled, report, platform))
        if cancelled.is_set():
            raise Cancelled()
        record = tess_record(data)
        record.setdefault("languages", {})
        for code, copy in staged:
            final = language_path(data, code)
            final.parent.mkdir(parents=True, exist_ok=True)
            os.replace(copy, final)
            record["languages"][code] = {"sha": blob_sha(final), "size": final.stat().st_size, "quality": "", **({"own": True} if own else {})}
            result["languages"].append(code)
        if staged:
            save_tess_record(data, record)
        report(t("Installed"), 1)
        return result
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def parse_languages(text):
    """The languages `tesseract --list-langs` prints (its first line says where it looked), without osd and the scripts."""
    return [line.strip() for line in str(text).splitlines()[1:]
            if line.strip() and line.strip() != "osd" and not line.strip().startswith("script/")]


def tesseract_languages(tesseract, own=None):
    """The languages Tesseract can read: those of its own folders, merged with those of Subtext's tessdata folder `own`
    (asked with --tessdata-dir) when that holds any."""
    languages = []
    for extra in [[]] + ([["--tessdata-dir", str(own)]] if own else []):
        listed = subprocess.run([tesseract, "--list-langs", *extra], capture_output=True, text=True, timeout=10, **HIDDEN)
        languages += parse_languages(listed.stdout)
    return sorted(dict.fromkeys(languages))


def spell_available():
    """Whether pyspellchecker, which MediaFlo ships, can be imported here."""
    try:
        import spellchecker  # noqa: F401
        return True
    except ImportError:
        return False


def tools(options, memory, host=None):
    """{"ffmpeg", "ffprobe", "tesseract", "seconv": paths or "", "version": Tesseract's version or "", "languages": its
    installed languages, including those in Subtext's own tessdata folder, "seconvVersion", "nocrDatabase": the nOCR
    database that would be read with or ""}. These are kept in `memory` until the chosen Tesseract, seconv, or language
    files change, as asking for them takes a moment. install_state() adds what the one-click nOCR install needs to know,
    and tess_state() what the Tesseract settings need."""
    use_host(host)
    tesseract = program("tesseract", options.get("tesseract", ""))
    data = data_folder(host)
    own = tessdata_folder(data) if data else None
    ours = tess_installed(data)
    # A reinstall or update replaces the program where it is, and languages come and go, so both are part of what is remembered.
    key = ("tesseract", tesseract, Path(tesseract).stat().st_mtime_ns if tesseract and Path(tesseract).exists() else 0,
           tuple((entry["code"], entry["size"]) for entry in ours))
    if key not in memory:
        languages, version = [], ""
        if tesseract:
            try:
                languages = tesseract_languages(tesseract, own if ours else None)
                said = subprocess.run([tesseract, "--version"], capture_output=True, text=True, timeout=10, **HIDDEN)
                found = re.search(r"tesseract\s+v?(\d+(?:\.\d+)+)", said.stdout + said.stderr, re.IGNORECASE)
                version = found.group(1) if found else ""
            except (OSError, subprocess.SubprocessError):
                pass
        memory[key] = {"languages": languages, "version": version}
    seconv = seconv_program(options.get("seconv", ""), data)
    # A reinstall replaces the program where it is, so its date is part of what the version is remembered for.
    seconv_key = ("seconv", seconv, Path(seconv).stat().st_mtime_ns if seconv and Path(seconv).exists() else 0)
    if seconv_key not in memory:
        memory[seconv_key] = seconv_version(seconv) if seconv else ""
    # MediaFlo 1.14.7+ shares the FFmpeg it uses, which may be its own copy rather than one on PATH.
    shared = getattr(host, "tool", None)
    return {"ffmpeg": program("ffmpeg", options.get("ffmpeg") or (shared("ffmpeg") if shared else "")),
            "ffprobe": program("ffprobe", options.get("ffprobe") or (shared("ffprobe") if shared else "")),
            "tesseract": tesseract, "defaultFolder": default_folder(), **memory[key],
            "seconv": seconv, "seconvVersion": memory[seconv_key],
            "nocrDatabase": nocr_database(options.get("nocrDatabase", ""), seconv, data=data), **install_state(data),
            "databases": database_list(data, nocr_database(options.get("nocrDatabase", ""), seconv, data=data)),
            "dictionaries": sorted(SPELL_LANGUAGES) if spell_available() else [],
            "tessdata": {"folder": str(own) if own else "", "languages": ours, "quality": tess_record(data).get("quality", "fast") if data else "fast"},
            "tesseractSetup": tess_state(data, tesseract)}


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


def keep_pictures(work, srt, found, owners, pictures, root, only=None):
    """Turn the work folder into the pictures kept for `srt`, with pictures.json listing each subtitle's pictures as
    MediaFlo's Clean up subtitles reads them, replacing any kept for that file before. With `only`, a set of subtitle numbers,
    just those subtitles' pictures are kept and listed, the rest are deleted. Returns the index's path."""
    listed, wanted = [], set()
    for number, (start, end, _text, events) in enumerate(found, 1):
        shown = [{"source": f"{place:06d}-source.png", "read": f"{place:06d}.png"}
                 for place, owner in enumerate(owners) if owner in events and pictures[place] is not None]
        if only is not None and number not in only:
            continue
        wanted.update(name for picture in shown for name in picture.values())
        listed.append({"number": number, "start": round(start, 3), "end": round(end, 3), "pictures": shown})
    if only is not None:
        for leftover in Path(work).glob("*.png"):
            if leftover.name not in wanted:
                leftover.unlink(missing_ok=True)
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


def read_pictures(pictures, tesseract, language, folder, cancelled, progress, workers=1, memory=None, keep=False, tessdata="", details=None):
    """The text Tesseract reads in each QImage, in order, read in batches so progress and cancelling keep up. With
    more than one worker, that many Tesseracts read batches at once. Pictures that are None are blank and read as "".
    With `keep`, the pictures stay in `folder` as 000012.png, numbered by their place in `pictures`. With `tessdata`, Tesseract
    reads that language data folder (--tessdata-dir), which is Subtext's own. With `details`, a list as long as `pictures`, Tesseract
    prints TSV and each picture's words with their confidences, [(word, 0-100)], are put in it; the text is the same."""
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
        if tessdata:
            command += ["--tessdata-dir", str(tessdata)]
        if details is not None:
            command += ["-c", "tessedit_create_tsv=1"]
        # The LSTM engine reads best; language data without it falls back to Tesseract's own choice.
        if memory.get(("legacy", tesseract, language)):
            output = run_cancellable(command, stop, environment)
        else:
            try:
                output = run_cancellable(command + ["--oem", "1"], stop, environment)
            except RuntimeError:
                output = run_cancellable(command, stop, environment)
                memory[("legacy", tesseract, language)] = True
        tsv = parse_tsv(output, len(numbers)) if details is not None else None
        pages = output.split("\f")
        for place, number in enumerate(numbers):
            if tsv is not None:
                texts[number] = tidy("\n".join(" ".join(word for word, _ in line) for line in tsv[place]))
                details[number] = lines_words(tsv[place])
            else:
                texts[number] = tidy(pages[place]) if place < len(pages) else ""
                if details is not None:
                    details[number] = []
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


def read_nocr(path, index, kind, found, cancelled, host, status, span=(0.0, 1.0)):
    """The cues Subtitle Edit's nOCR reads in one track: the track is taken out of the video untouched, as a .sup for
    Blu-ray or a one-track Matroska file for DVD (FFmpeg can't write a VobSub .idx and .sub, and seconv reads
    VobSub from Matroska), then read by seconv. Returns [(start, end, text)]. Progress is reported within `span` of the whole."""
    def report(fraction):
        host.report(status, span[0] + (span[1] - span[0]) * fraction)

    with tempfile.TemporaryDirectory(prefix="subtext-") as folder:
        work = Path(folder)
        (work / "text").mkdir()
        source = work / ("track.sup" if kind == "PGS" else "track.mkv")
        run_cancellable([found["ffmpeg"], "-nostdin", "-v", "error", "-y", "-i", str(path), "-map", f"0:{index}",
                         "-c", "copy", "-f", "sup" if kind == "PGS" else "matroska", str(source)], cancelled)
        if not source.is_file() or source.stat().st_size == 0:
            raise RuntimeError("That track has no subtitles to read.")
        report(0.1)

        def progress(line):
            seen = NOCR_PROGRESS.search(line)
            if seen and int(seen.group(2)):
                report(0.1 + 0.9 * min(1, int(seen.group(1)) / int(seen.group(2))))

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


# Doubtful lines: how sure Tesseract was of each word, which words a dictionary doesn't know, and, in "Both" mode, a second
# reading of the doubtful lines by nOCR.

DOUBT_LEVEL = 60       # A word Tesseract is less than this sure of makes its line doubtful, and so does an average 15 above it.
DOUBT_MEAN_GAP = 15
ALIGN_TOLERANCE = 0.5  # Seconds a cue's start or end may differ between Tesseract's cues and seconv's.
SIDECARS_KEPT = 300    # How many tracks' review files are kept, newest first.
SPELL_LANGUAGES = {"ar", "de", "en", "es", "eu", "fa", "fr", "it", "lv", "nl", "pt", "ru"}
TESSERACT_TO_SPELL = {code[1]: code[0] for code in LANGUAGES.values()}
WORD = re.compile(r"[^\W\d_]+(?:['’][^\W\d_]+)*")
ELISIONS = {"qu", "jusqu", "lorsqu", "puisqu", "quoiqu", "presqu"}
_dictionaries, _dictionary_lock = {}, threading.Lock()


class Dictionary:
    """A spelling dictionary for one language (pyspellchecker, which MediaFlo ships): known(word) says whether it has the word."""

    def __init__(self, checker):
        self.checker = checker

    def known(self, word):
        return bool(self.checker.known([word.lower()]))


def spell_language(reading):
    """pyspellchecker's code for the Tesseract language(s) `reading`, such as "en" for "eng+eng_custom", or ""."""
    for part in str(reading or "").split("+"):
        code = TESSERACT_TO_SPELL.get(part) or TESSERACT_TO_SPELL.get(part.split("_")[0])
        if code in SPELL_LANGUAGES:
            return code
    return ""


def dictionary_for(reading):
    """The Dictionary for the language Tesseract reads with, or None when pyspellchecker isn't there or has no such language."""
    code = spell_language(reading)
    if not code:
        return None
    with _dictionary_lock:
        if code not in _dictionaries:
            try:
                from spellchecker import SpellChecker
                _dictionaries[code] = Dictionary(SpellChecker(language=code))
            except Exception:  # not installed, or its data is missing: the dictionary is then left out
                _dictionaries[code] = None
        return _dictionaries[code]


def unknown_words(text, dictionary):
    """The words of `text` the dictionary doesn't know, leaving out what is probably a name or a number: words with a capital
    letter (unless the whole line is in capitals), words with digits, single letters, and the parts of elisions such as l'homme."""
    if dictionary is None:
        return []
    text = re.sub(r"<[^>]*>|\{[^}]*\}|[♪♫]", " ", text)
    letters = [character for character in text if character.isalpha()]
    shouting = len(letters) > 3 and sum(character.isupper() for character in letters) >= 0.8 * len(letters)
    missing = []
    for word in WORD.findall(text):
        if not shouting and any(character.isupper() for character in word):
            continue
        word = word.lower().replace("’", "'")
        if len(word) < 2 or dictionary.known(word):
            continue
        if "'" in word:
            pieces = [piece for piece in word.split("'") if len(piece) > 1 and piece not in ELISIONS]
            if all(dictionary.known(piece) for piece in pieces):
                continue
        missing.append(word)
    return missing


def parse_tsv(output, count):
    """Per picture of a Tesseract run on a list of `count` pictures, its lines as [[(word, confidence)]], from the TSV Tesseract
    printed (page_num is the picture's place in the list, from 1). None when `output` isn't TSV."""
    rows = output.splitlines()
    if not rows or not rows[0].startswith("level\tpage_num"):
        return None
    pictures = [[] for _ in range(count)]
    place = {}
    for row in rows[1:]:
        columns = row.split("\t", 11)
        if len(columns) < 12 or columns[0] != "5":
            continue
        try:
            page, confidence = int(columns[1]) - 1, float(columns[10])
        except ValueError:
            continue
        word = columns[11].strip()
        if not word or not 0 <= page < count:
            continue
        line = (columns[2], columns[3], columns[4])
        if place.get(page) != line:
            pictures[page].append([])
            place[page] = line
        pictures[page][-1].append((word, max(0.0, confidence)))
    return pictures


def lines_words(lines):
    """The words with a letter or digit in them, with their confidences, out of lines as parse_tsv gives them; a lone | counts
    as the I tidy() makes of it."""
    return [(word, confidence) for line in lines for word, confidence in line
            if any(character.isalnum() for character in word) or word == "|"]


def score_cue(words, text, dictionary, level=DOUBT_LEVEL, use_dictionary=True):
    """How sure the reading of one cue is: {"mean", "min", "unknown": [words], "doubtful"} from its words' confidences
    [(word, 0-100)] and the words of its text a dictionary doesn't know. Doubtful when one word is below `level`, or the
    average is below level + 15, or a word is missing from the dictionary."""
    confidences = [confidence for _word, confidence in words]
    unknown = unknown_words(text, dictionary) if use_dictionary else []
    mean = round(sum(confidences) / len(confidences), 1) if confidences else None
    low = round(min(confidences), 1) if confidences else None
    doubtful = bool(unknown) or (low is not None and (low < level or mean < min(100, level + DOUBT_MEAN_GAP)))
    return {"mean": mean, "min": low, "unknown": unknown, "doubtful": doubtful}


def align_cues(found, other, tolerance=ALIGN_TOLERANCE):
    """For each of `found`'s cues ((start, end, ...)), the cues of `other` that are the same subtitle, as a list of indexes into
    `other`. Each `other` cue belongs to the `found` cue it overlaps most (or, failing any overlap, the nearest within
    `tolerance` seconds). One cue may take several (a subtitle split in two), and the group counts only when it starts and ends
    where the cue does, within `tolerance`; a cue made out of two of ours, or one left out, has no match."""
    groups = [[] for _ in found]
    for place, cue in enumerate(other):
        best, best_overlap = None, 0.0
        for number, mine in enumerate(found):
            overlap = min(mine[1], cue[1]) - max(mine[0], cue[0])
            if overlap > best_overlap:
                best, best_overlap = number, overlap
        if best is None:
            gaps = [(max(mine[0] - cue[1], cue[0] - mine[1], 0), number) for number, mine in enumerate(found)]
            gap, number = min(gaps, default=(tolerance + 1, None))
            best = number if gap <= tolerance else None
        if best is not None:
            groups[best].append(place)
    matched = []
    for mine, group in zip(found, groups):
        group.sort(key=lambda place: other[place][0])
        fits = group and abs(other[group[0]][0] - mine[0]) <= tolerance and abs(other[group[-1]][1] - mine[1]) <= tolerance
        matched.append(group if fits else [])
    return matched


def same_words(first, second):
    """Whether two readings say the same, ignoring spacing, capitals and punctuation."""
    def squash(text):
        return re.sub(r"[\W_]+", "", re.sub(r"<[^>]*>", "", text)).casefold()
    return squash(first) == squash(second)


def choose_reading(tesseract_text, nocr_text, dictionary):
    """("tesseract" or "nocr", agree): the reading with fewer words the dictionary doesn't know; a tie, and no dictionary, keep
    Tesseract's. `agree` is true when both read the same words."""
    if same_words(tesseract_text, nocr_text):
        return "tesseract", True
    if dictionary is not None and len(unknown_words(nocr_text, dictionary)) < len(unknown_words(tesseract_text, dictionary)):
        return "nocr", False
    return "tesseract", False


def lines_text(count):
    return t("1 line") if count == 1 else t("{n} lines", n=count)


def summary_text(summary):
    """A sentence or two about how a track was read, from its summary numbers."""
    lines, doubtful = lines_text(summary["lines"]), summary["doubtful"]
    if summary["engine"] == "both":
        if summary["checked"]:
            said = t("Read {lines}: {tesseract} by Tesseract, {checked} checked with nOCR ({changed} changed).", lines=lines,
                     tesseract=summary["lines"] - summary["checked"], checked=summary["checked"], changed=summary["changed"])
        elif summary.get("nocrFailed"):
            said = t("Read {lines} with Tesseract. nOCR couldn't read this track ({reason}), so doubtful lines were kept as Tesseract read them.",
                     lines=lines, reason=summary["nocrFailed"])
        elif summary["nocrMissing"]:
            said = t("Read {lines} with Tesseract. nOCR isn't installed, doubtful lines were kept as Tesseract read them.", lines=lines)
        else:
            said = t("Read {lines} with Tesseract. None needed a second look from nOCR.", lines=lines)
        if doubtful == 0:
            return said + " " + t("No lines still doubtful.")
        return said + " " + (t("1 line still doubtful.") if doubtful == 1 else t("{n} lines still doubtful.", n=doubtful))
    said = t("Read {lines} with Tesseract.", lines=lines)
    if doubtful == 0:
        return said + " " + t("No doubtful lines.")
    return said + " " + (t("1 line looks doubtful.") if doubtful == 1 else t("{n} lines look doubtful.", n=doubtful))


def make_summary(records, engine, nocr_missing=False, nocr_failed=""):
    checked = [record for record in records if record.get("checked")]
    summary = {"engine": engine, "lines": len(records), "checked": len(checked),
               "changed": sum(1 for record in checked if record["changed"]),
               "doubtful": sum(1 for record in records if record["doubtful"]),
               "nocrMissing": bool(nocr_missing), "nocrFailed": nocr_failed}
    summary["text"] = summary_text(summary)
    return summary


def hybrid_choose(records, nocr_cues, dictionary):
    """Compare each doubtful record's text with what nOCR read in the same place, and keep the one the rule prefers. Records are
    changed in place: "engine", "text", "checked", "changed", "doubtful", and "alt", the other engine's text."""
    matched = align_cues([(record["start"], record["end"]) for record in records], nocr_cues)
    for record, group in zip(records, matched):
        if not record["doubtful"] or not group:
            continue
        other = "\n".join(nocr_cues[place][2] for place in group)
        winner, agree = choose_reading(record["text"], other, dictionary)
        record["checked"] = True
        if agree:
            record["doubtful"] = False
        elif winner == "nocr":
            record["alt"] = {"engine": "tesseract", "text": record["text"]}
            record["engine"], record["text"], record["changed"] = "nocr", other, True
            record["mean"] = record["min"] = None
            record["unknown"] = unknown_words(other, dictionary)
            record["doubtful"] = bool(record["unknown"])
        else:
            record["alt"] = {"engine": "nocr", "text": other}


# The review files: what was read, cue by cue, kept in Subtext's data folder with its pictures, not beside the user's videos.

def srt_key(srt):
    return hashlib.sha1(str(Path(srt).resolve()).encode("utf-8")).hexdigest()[:16]


def review_root(host):
    return pictures_root(host).parent / "review"


def sidecar_path(host, srt):
    return review_root(host) / f"{srt_key(srt)}.json"


def write_sidecar(host, srt, content):
    root = review_root(host)
    root.mkdir(parents=True, exist_ok=True)
    target = sidecar_path(host, srt)
    temporary = target.with_suffix(".json.new")
    temporary.write_text(json.dumps(content, ensure_ascii=False), encoding="utf-8")
    os.replace(temporary, target)
    kept = sorted(root.glob("*.json"), key=lambda path: path.stat().st_mtime, reverse=True)
    for old in kept[SIDECARS_KEPT:]:
        old.unlink(missing_ok=True)


def read_sidecar(host, srt):
    try:
        content = json.loads(sidecar_path(host, srt).read_text(encoding="utf-8"))
        return content if isinstance(content, dict) else None
    except (OSError, ValueError):
        return None


def review_state(host, srt):
    """What the review panel shows for one SRT: {"srt", "name", "summary", "doubtful": [cue...], "total"}, each cue with its
    pictures as full paths (empty where a picture is gone). No cues when nothing was kept for the file."""
    content = read_sidecar(host, srt)
    if not content:
        return {"srt": str(srt), "name": Path(srt).name, "summary": "", "doubtful": [], "total": 0}
    folder = Path(content.get("pictures") or "")
    shown = []
    for record in content.get("cues") or []:
        if not record.get("doubtful"):
            continue
        pictures = [{kind: str(folder / picture[kind]) if (folder / picture[kind]).is_file() else "" for kind in ("source", "read")}
                    for picture in record.get("pictures") or []]
        shown.append({**{key: record.get(key) for key in ("number", "start", "end", "text", "engine", "mean", "min", "unknown", "alt")},
                      "time": f"{srt_time(record['start'])} → {srt_time(record['end'])}", "pictures": pictures})
    return {"srt": str(srt), "name": Path(srt).name, "summary": (content.get("summary") or {}).get("text", ""),
            "doubtful": shown, "total": len(content.get("cues") or [])}


BLOCK_BREAK = re.compile(r"((?:\r?\n)[ \t]*(?:\r?\n)+)")


def rewrite_srt(text, edits, timings):
    """`text` (an SRT file) with the text of the cues in `edits` ({number: new text}) replaced, and everything else, numbers,
    times, other cues, and line endings, left as it was. A cue is only changed where its number and times are those in `timings`
    ({number: (start, end)}). Returns (new text, [numbers changed])."""
    newline = "\r\n" if "\r\n" in text else "\n"
    pieces, changed = BLOCK_BREAK.split(text), []
    for place in range(0, len(pieces), 2):
        lines = [line.rstrip("\r") for line in pieces[place].split("\n")]
        start = next((number for number, line in enumerate(lines[:3]) if SRT_TIMES.search(line)), None)
        if not start:
            continue
        label = lines[start - 1].strip().lstrip("\ufeff")
        if not label.isdigit() or int(label) not in edits or int(label) not in timings:
            continue
        found = SRT_TIMES.search(lines[start])
        begin = int(found.group(1)) * 3600 + int(found.group(2)) * 60 + int(found.group(3)) + int(found.group(4).ljust(3, "0")[:3]) / 1000
        end = int(found.group(5)) * 3600 + int(found.group(6)) * 60 + int(found.group(7)) + int(found.group(8).ljust(3, "0")[:3]) / 1000
        wanted = timings[int(label)]
        if abs(begin - wanted[0]) > 0.01 or abs(end - wanted[1]) > 0.01:
            continue
        new = [line.strip() for line in str(edits[int(label)]).splitlines() if line.strip()]
        if not new:
            continue
        tail = pieces[place][len(pieces[place].rstrip("\r\n")):]
        pieces[place] = newline.join(lines[:start + 1] + new) + tail
        changed.append(int(label))
    return "".join(pieces), changed


def apply_review(host, srt, edits=None, accepted=None):
    """Save a review: `edits` {number: text} are written into the SRT (numbers and times kept), and those and the `accepted`
    numbers (marked fine, or accepted as they are) stop being doubtful. Returns {"saved", "skipped", "remaining", "summary"}:
    lines written, edits whose place in the file wasn't found, doubtful lines left, and the track's new summary."""
    srt = Path(srt)
    content = read_sidecar(host, srt)
    if not content:
        raise RuntimeError(t("Subtext has nothing to review for {name}.", name=srt.name))
    edits = {int(number): str(text) for number, text in (edits or {}).items()}
    by_number = {record["number"]: record for record in content["cues"]}
    timings = {number: (by_number[number]["start"], by_number[number]["end"]) for number in edits if number in by_number}
    changed = []
    if edits:
        try:
            raw = srt.read_bytes()
            current = raw.decode("utf-8-sig")
        except OSError as error:
            raise RuntimeError(t("{name} could not be read ({error}).", name=srt.name, error=error)) from error
        rewritten, changed = rewrite_srt(current, edits, timings)
        if changed:
            temporary = srt.with_name(f".{srt.name}.part")
            temporary.write_bytes((b"\xef\xbb\xbf" if raw.startswith(b"\xef\xbb\xbf") else b"") + rewritten.encode("utf-8"))
            os.replace(temporary, srt)
    for number in changed:
        by_number[number].update(text="\n".join(line.strip() for line in edits[number].splitlines() if line.strip()),
                                 engine="edited", doubtful=False, reviewed="edited")
    for number in accepted or []:
        record = by_number.get(int(number))
        if record and int(number) not in changed and int(number) not in edits:
            record.update(doubtful=False, reviewed="fine")
    content["summary"]["doubtful"] = sum(1 for record in content["cues"] if record["doubtful"])
    content["summary"]["text"] = summary_text(content["summary"])
    write_sidecar(host, srt, content)
    return {"saved": len(changed), "skipped": len([number for number in edits if number not in changed]),
            "remaining": content["summary"]["doubtful"], "summary": content["summary"]["text"]}


def read_track(options, host):
    """Reads one picture subtitle track and writes its SRT. Returns {"srt", "cues", "language", ...}: with Tesseract, also
    "summary" (how the track was read), "doubtful" (lines worth a second look), and "pictures" (the index kept for Clean up
    subtitles) or "reviewPictures" (the pictures of the doubtful lines, kept for review when pictures aren't kept otherwise)."""
    path, index, kind = Path(options["path"]), int(options["index"]), options.get("kind", "PGS")
    found = tools(options, host.memory, host)
    engine = options.get("ocrEngine") if options.get("ocrEngine") in ("nocr", "both") else "tesseract"
    nocr, both = engine == "nocr", engine == "both"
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
    if not nocr:
        # The user's own choice for a language, such as eng+eng_custom; entries naming what isn't installed are left out.
        reading = parse_language_rules(options.get("tessLanguages", ""), installed)[0].get(reading, reading)
    # Language data Subtext installed itself is read from its own folder; the system's, from where Tesseract keeps it.
    data = data_folder(host)
    tessdata = tessdata_for(data, reading)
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
    # The pictures are kept for Clean up subtitles unless turned off; those of doubtful lines are kept for review either way.
    keep = options.get("keepPictures") is not False
    root = pictures_root(host)
    root.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix=".part-", dir=root))
    try:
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
            pictures, owners = [], []
            for number, event in enumerate(events):
                if cancelled.is_set():
                    raise Cancelled()
                # Top to bottom, then left to right, as the text reads.
                for image in sorted(event["images"], key=lambda image: (image[1], image[0])):
                    picture = ink_picture(image, scale, steps)
                    if picture is not None:
                        source_picture(image).save(str(work / f"{len(pictures):06d}-source.png"))
                    pictures.append(picture)
                    owners.append(number)
            if mixed_languages(data, reading):
                tessdata = merge_tessdata(data, reading, found["tesseract"], Path(folder) / "tessdata")
            details = [None] * len(pictures)
            # With nOCR to follow, Tesseract's part is the first two thirds of the progress.
            top = 0.65 if both else 1.0
            texts = read_pictures(pictures, found["tesseract"], reading, str(work), cancelled,
                                  lambda done: host.report(status, 0.1 + (top - 0.1) * done), options.get("workers") or 1,
                                  host.memory, True, tessdata, details=details)
            joined = [""] * len(events)
            for number, text in zip(owners, texts):
                if text:
                    joined[number] = f"{joined[number]}\n{text}" if joined[number] else text
            sourced = sourced_cues(events, joined)
            if not sourced:
                raise RuntimeError("No text could be read from that track.")
            places = {}
            for place, owner in enumerate(owners):
                places.setdefault(owner, []).append(place)
            dictionary = dictionary_for(reading)
            level = options.get("doubtLevel")
            level = level if isinstance(level, (int, float)) and 1 <= level <= 100 else DOUBT_LEVEL
            records = []
            for number, (start, end, text, numbers) in enumerate(sourced, 1):
                words = [word for owner in numbers for place in places.get(owner, []) for word in details[place] or []]
                shown = [{"source": f"{place:06d}-source.png", "read": f"{place:06d}.png"}
                         for owner in numbers for place in places.get(owner, []) if pictures[place] is not None]
                records.append({"number": number, "start": round(start, 3), "end": round(end, 3), "text": text, "engine": "tesseract",
                                **score_cue(words, text, dictionary, level, options.get("doubtDictionary") is not False),
                                "checked": False, "changed": False, "alt": None, "reviewed": "", "pictures": shown})
            nocr_missing, nocr_failed = False, ""
            if both and any(record["doubtful"] for record in records):
                if found["seconv"] and found["nocrDatabase"]:
                    try:
                        nocr_cues = read_nocr(path, index, kind, found, cancelled, host, f"Checking doubtful lines in {path.name} with nOCR",
                                              span=(top, 1.0))
                        hybrid_choose(records, nocr_cues, dictionary)
                    except Cancelled:
                        raise
                    except RuntimeError as error:
                        nocr_failed = str(error).rstrip(".")
                else:
                    nocr_missing = True
            summary = make_summary(records, "both" if both else "tesseract", nocr_missing, nocr_failed)
            found_cues = [(record["start"], record["end"], record["text"]) for record in records]
            named = save_srt(found_cues, path, language, save_in, naming, target, options)
    except BaseException:
        shutil.rmtree(work, ignore_errors=True)
        raise
    # Pictures kept for review only, when the user keeps none: those of the doubtful lines.
    doubtful = {record["number"] for record in records if record["doubtful"]}
    if keep or doubtful:
        index_path = keep_pictures(work, named, sourced, owners, pictures, root, None if keep else doubtful)
    else:
        shutil.rmtree(work, ignore_errors=True)
        index_path = None
    for record in records:
        if not keep and record["number"] not in doubtful:
            record["pictures"] = []
    write_sidecar(host, named, {"version": 1, "srt": str(named), "video": str(path), "language": reading, "engine": engine,
                                "pictures": str(pictures_folder(root, named)) if index_path else "", "summary": summary,
                                "cues": records})
    return {"srt": str(named), "cues": len(records), "language": reading, "captions": naming.captions,
            "forced": naming.forced, "guessed": naming.guessed, "pictures": str(index_path) if index_path and keep else "",
            "reviewPictures": str(index_path) if index_path and not keep else "", "summary": summary["text"],
            "doubtful": summary["doubtful"], "checked": summary["checked"], "changed": summary["changed"]}


# MediaFlo's worker functions.

def action(name, options, host):
    use_host(host)
    if name == "scan":
        ffprobe = tools(options, host.memory, host)["ffprobe"]
        videos = []
        for path in options.get("paths") or []:
            try:
                videos.append({"path": path, "tracks": picture_tracks(path, ffprobe), "error": ""})
            except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
                videos.append({"path": path, "tracks": [], "error": str(error)})
        return json.dumps(videos)
    if name.startswith("nocr-"):
        return nocr_action(name, options, host)
    if name.startswith("tess-"):
        return tess_action(name, options, host)
    if name == "read":
        try:
            return json.dumps({**read_track(options, host), "path": options["path"], "index": int(options["index"])})
        except Cancelled:
            raise RuntimeError("Stopped.") from None
    raise ValueError(f"Subtext has no action called {name}.")


def nocr_action(name, options, host):
    """The nOCR install's actions, run on MediaFlo's worker thread: "nocr-install" (SeConv and/or a database from
    Subtitle Edit's GitHub), "nocr-install-files" (what the user downloaded), "nocr-databases" (the choice of databases),
    and "nocr-check" (whether there is a newer SeConv). Each returns JSON; a failure raises with a plain message."""
    data = data_folder(host)
    if data is None:
        raise RuntimeError(t("MediaFlo gave Subtext no folder of its own to install into."))

    def report(text, fraction=None):
        host.report(text, None if fraction is None else max(0, min(1, fraction)))

    try:
        if name == "nocr-install":
            return json.dumps(install_online(data, bool(options.get("seconv", True)), str(options.get("database") or ""),
                                             host.cancelled, report))
        if name == "nocr-install-files":
            return json.dumps(install_files(data, list(options.get("files") or []), host.cancelled, report))
        if name == "nocr-databases":
            return json.dumps(list_databases(http_get))
        if name == "nocr-check":
            return json.dumps(check_for_update(data))
        if name == "nocr-install-own":
            return json.dumps(add_own_databases(data, list(options.get("files") or []), host.cancelled, report))
        if name == "nocr-remove-databases":
            return json.dumps(remove_databases(data, list(options.get("names") or [])))
    except Cancelled:
        raise RuntimeError(t("Stopped.")) from None
    except InstallError as error:
        raise RuntimeError(str(error)) from None
    raise ValueError(f"Subtext has no action called {name}.")


def tess_action(name, options, host):
    """The Tesseract install's actions, run on MediaFlo's worker thread: "tess-languages" (the language list from GitHub),
    "tess-install-languages", "tess-remove-languages", "tess-install-program" (the Windows installer or Homebrew),
    "tess-install-files" (what the user downloaded), and "tess-check" (newer language data or program?). Each returns JSON;
    a failure raises with a plain message in MediaFlo's language."""
    data = data_folder(host)
    if data is None:
        raise RuntimeError(t("MediaFlo gave Subtext no folder of its own to install into."))
    quality = options.get("quality") if options.get("quality") in TESSDATA_REPOS else "fast"

    def report(text, fraction=None):
        host.report(text, None if fraction is None else max(0, min(1, fraction)))

    try:
        if name == "tess-languages":
            return json.dumps(language_choices(http_get, quality, data, options.get("defaultLanguage", ""), options.get("fallbackLanguage", "")))
        if name == "tess-install-languages":
            return json.dumps(install_languages(data, list(options.get("languages") or []), quality, host.cancelled, report))
        if name == "tess-remove-languages":
            return json.dumps(remove_languages(data, list(options.get("languages") or [])))
        if name == "tess-install-own":
            return json.dumps(add_own_languages(data, list(options.get("files") or []), host.cancelled, report))
        found = tools(options, host.memory, host)
        if name == "tess-install-program":
            update = bool(options.get("update"))
            if sys.platform == "win32":
                done = install_tesseract_windows(data, found["tesseract"] if update else "", host.cancelled, report)
            elif sys.platform == "darwin":
                done = install_tesseract_brew(host.cancelled, report, update)
            else:
                raise InstallError(t("Subtext can't install Tesseract on Linux. Its settings show the command to run."))
            return json.dumps(done)
        if name == "tess-install-files":
            return json.dumps(install_tess_files(data, list(options.get("files") or []), host.cancelled, report, current=found["tesseract"]))
        if name == "tess-check":
            return json.dumps({"languages": check_languages(data, http_get, quality), "program": check_program(found)})
    except Cancelled:
        raise RuntimeError(t("Stopped.")) from None
    except InstallError as error:
        raise RuntimeError(str(error)) from None
    raise ValueError(f"Subtext has no action called {name}.")


def query(name, options, host):
    use_host(host)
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
    if name == "review":
        # The doubtful lines of one subtitle file, with their pictures, for the review panel.
        return json.dumps(review_state(host, options.get("srt", "")))
    if name == "review-save":
        try:
            return json.dumps(apply_review(host, options.get("srt", ""), options.get("edits") or {}, options.get("accepted") or []))
        except (RuntimeError, ValueError) as error:
            return json.dumps({"error": str(error)})
    if name == "languages-check":
        # Whether the "Tesseract languages" setting names installed languages.
        found = tools(options, host.memory, host)
        rules, problems = parse_language_rules(options.get("text", ""), found["languages"] + [entry["code"] for entry in found["tessdata"]["languages"]])
        return json.dumps({"rules": rules, "problems": problems})
    if name == "forget":
        # Pictures kept for review: those of the subtitles named, or with "older", any left from earlier sessions.
        older = options.get("older")
        indexes = None if older is not None else list(options.get("pictures") or [])
        return str(forget_pictures(pictures_root(host), indexes, float(older) if older is not None else None))
    return ""
