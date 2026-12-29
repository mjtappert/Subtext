"""Installing Tesseract: language data in Subtext's own tessdata folder (listed from GitHub, checked by size and git SHA,
read with --tessdata-dir), the program per system (UB Mannheim's installer on Windows, Homebrew on macOS, the exact
command on Linux), install from downloaded files, and the About credits. Network, subprocesses, and files are mocked;
one real test runs with TESS_NETWORK=1."""
import hashlib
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
sys.path.insert(0, str(HERE / "tests"))

import subtext  # noqa: E402
from test_install import Response  # noqa: E402

ENG, FRA, OSD = b"eng-data" * 500, b"fra-data" * 300, b"osd-data" * 200
LATIN = b"latin-script" * 100


def sha(content):
    return hashlib.sha1(b"blob %d\0" % len(content) + content).hexdigest()


def listing(files):
    return [{"name": name, "type": "file", "size": len(body), "sha": sha(body)} for name, body in files.items()] + \
        [{"name": "script", "type": "dir", "size": 0, "sha": "d"}, {"name": "README.md", "type": "file", "size": 5, "sha": "r"}]


class Hub:
    """GitHub as `get(url, stream, api)`: the contents of tessdata_fast and tessdata_best, their raw files, UB Mannheim."""
    def __init__(self, fast=None, best=None, scripts=None, releases=None, site=None, installer=b"MZinstaller" * 50, fail=None):
        self.fast = {"eng.traineddata": ENG, "fra.traineddata": FRA, "osd.traineddata": OSD} if fast is None else fast
        self.best = {"eng.traineddata": ENG + b"best", "fra.traineddata": FRA + b"best"} if best is None else best
        self.scripts = {"Latin.traineddata": LATIN} if scripts is None else scripts
        self.releases, self.site, self.installer, self.fail, self.requests = releases, site, installer, fail, []

    def __call__(self, url, stream=False, api=False):
        self.requests.append(url)
        if self.fail:
            return self.fail(url)
        for quality, files in (("fast", self.fast), ("best", self.best)):
            repo = f"tesseract-ocr/tessdata_{quality}"
            if url == f"https://api.github.com/repos/{repo}/contents":
                return Response(json.dumps(listing(files)).encode())
            if url == f"https://api.github.com/repos/{repo}/contents/script":
                return Response(json.dumps(listing(self.scripts)[:-2]).encode())
            if url.startswith(f"https://github.com/{repo}/raw/main/"):
                name = url.rsplit("/raw/main/", 1)[1]
                return Response(files.get(name) or self.scripts.get(name.split("/")[-1], b"") if name.startswith("script/") else files.get(name, b""),
                                200 if name in files or name.startswith("script/") else 404)
        if url.endswith("/UB-Mannheim/tesseract/releases/latest"):
            release = self.releases if self.releases is not None else {"tag_name": "v5.4.0.20240606", "assets": [
                {"name": "tesseract-ocr-w64-setup-5.4.0.20240606.exe", "size": len(self.installer),
                 "browser_download_url": "https://github.com/UB-Mannheim/tesseract/releases/download/v5.4.0.20240606/tesseract-ocr-w64-setup-5.4.0.20240606.exe"}]}
            return Response(json.dumps(release).encode())
        if url == subtext.UB_SITE:
            names = self.site if self.site is not None else ["tesseract-ocr-w64-setup-5.4.0.20240606.exe"]
            return Response("".join(f'<a href="{name}">{name}</a>' for name in names).encode())
        if url.endswith(".exe"):
            return Response(self.installer)
        return Response(b"", 404)


class Case(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.data = self.root / "data"
        self.data.mkdir()
        self.cancelled = threading.Event()
        self.reports = []

    def report(self, text, fraction=None):
        self.reports.append((text, fraction))

    def install(self, hub, codes=("eng", "fra"), quality="fast"):
        return subtext.install_languages(self.data, list(codes), quality, self.cancelled, self.report, hub)


class LanguageListTests(Case):
    def test_the_list_keeps_traineddata_files_adds_scripts_and_gives_names(self):
        found = subtext.tessdata_listing(Hub(), "fast")
        codes = {entry["code"]: entry for entry in found}
        self.assertEqual(set(codes), {"eng", "fra", "osd", "script/Latin"})
        self.assertEqual((codes["fra"]["name"], codes["fra"]["size"], codes["fra"]["sha"]), ("French", len(FRA), sha(FRA)))
        self.assertEqual(codes["script/Latin"]["name"], "Latin script")
        self.assertTrue(codes["script/Latin"]["script"])
        self.assertEqual(found[-1]["code"], "script/Latin")  # languages first, then scripts
        self.assertNotIn("README", " ".join(codes))

    def test_a_code_without_a_name_shows_the_code_and_a_missing_scripts_folder_is_not_an_error(self):
        def fail(url):
            return Response(b"{}", 404) if url.endswith("/script") else Response(json.dumps(listing({"zzz.traineddata": b"x" * 5})).encode())
        found = subtext.tessdata_listing(Hub(fail=fail), "fast")
        self.assertEqual([(entry["code"], entry["name"]) for entry in found], [("zzz", "zzz")])

    def test_fast_and_best_read_their_own_repositories(self):
        hub = Hub()
        best = {entry["code"]: entry for entry in subtext.tessdata_listing(hub, "best")}
        self.assertEqual(best["eng"]["size"], len(ENG + b"best"))
        self.assertTrue(any("tessdata_best" in url for url in hub.requests))
        with self.assertRaises(subtext.InstallError):
            subtext.tessdata_listing(hub, "medium")

    def test_the_default_fallback_and_osd_are_ticked_first(self):
        self.assertEqual(subtext.wanted_languages("fr", "mediaflo"), ["fra", "osd"])
        self.assertEqual(subtext.wanted_languages("fr", "eng"), ["fra", "eng", "osd"])
        self.assertEqual(subtext.wanted_languages("", "mediaflo"), ["eng", "osd"])
        self.assertEqual(subtext.wanted_languages("", "deu"), ["deu", "osd"])
        self.assertEqual(subtext.wanted_languages("de", ""), ["deu", "osd"])

    def test_what_is_installed_is_not_ticked_again(self):
        self.install(Hub(), ["fra"])
        choices = subtext.language_choices(Hub(), "fast", self.data, "fr", "eng")
        self.assertEqual(choices["preselected"], ["eng", "osd"])
        self.assertTrue({entry["code"]: entry for entry in choices["languages"]}["fra"]["installed"])


class DownloadTests(Case):
    def test_languages_are_downloaded_checked_and_kept_in_subtexts_tessdata_folder(self):
        done = self.install(Hub(), ["eng", "fra", "script/Latin"])
        folder = self.data / "tesseract" / "tessdata"
        self.assertEqual((folder / "eng.traineddata").read_bytes(), ENG)
        self.assertEqual((folder / "script" / "Latin.traineddata").read_bytes(), LATIN)
        self.assertEqual(done["languages"], ["eng", "fra", "script/Latin"])
        self.assertEqual(self.reports[-1][1], 1)
        record = json.loads((self.data / "tesseract" / "installed.json").read_text())
        self.assertEqual(record["languages"]["fra"], {"sha": sha(FRA), "size": len(FRA), "quality": "fast"})
        self.assertEqual([entry["code"] for entry in subtext.tess_installed(self.data)], ["eng", "fra", "script/Latin"])
        self.assertEqual(list((self.data / "tesseract").glob(".staging-*")), [])

    def test_best_installs_from_tessdata_best(self):
        self.install(Hub(), ["eng"], "best")
        self.assertEqual((self.data / "tesseract" / "tessdata" / "eng.traineddata").read_bytes(), ENG + b"best")

    def test_a_wrong_size_changes_nothing_and_keeps_the_old_file(self):
        self.install(Hub(), ["eng"])
        hub = Hub(fast={"eng.traineddata": ENG, "fra.traineddata": FRA})
        original = hub.__call__

        def cut(url, stream=False, api=False):
            return Response(ENG[:-10]) if url.endswith("/eng.traineddata") else original(url, stream, api)
        with self.assertRaisesRegex(subtext.InstallError, "incomplete or damaged"):
            self.install(cut, ["fra", "eng"])
        folder = self.data / "tesseract" / "tessdata"
        self.assertEqual((folder / "eng.traineddata").read_bytes(), ENG)
        self.assertFalse((folder / "fra.traineddata").exists(), "fra came first, but nothing is put in place until all pass")

    def test_a_wrong_git_sha_changes_nothing(self):
        self.install(Hub(), ["eng"])
        same_size = ENG.replace(b"e", b"E", 1)
        original = Hub()

        def swapped(url, stream=False, api=False):
            return Response(same_size) if url.endswith("/eng.traineddata") else original(url, stream, api)
        with self.assertRaisesRegex(subtext.InstallError, "checksum"):
            self.install(swapped, ["eng"])
        self.assertEqual((self.data / "tesseract" / "tessdata" / "eng.traineddata").read_bytes(), ENG)

    def test_a_web_page_instead_of_data_is_refused(self):
        page = b"<!DOCTYPE html><html>" + b"x" * (len(ENG) - 21)
        hub = Hub(fast={"eng.traineddata": ENG})
        original = hub.__call__
        listed = listing({"eng.traineddata": page})

        def pages(url, stream=False, api=False):
            if url.endswith("tessdata_fast/contents"):
                return Response(json.dumps(listed).encode())
            return Response(page) if url.endswith("/eng.traineddata") else original(url, stream, api)
        with self.assertRaisesRegex(subtext.InstallError, "web page"):
            self.install(pages, ["eng"])

    def test_unknown_languages_and_odd_names_are_refused(self):
        with self.assertRaisesRegex(subtext.InstallError, "no language called xyz"):
            self.install(Hub(), ["xyz"])
        with self.assertRaisesRegex(subtext.InstallError, "not the name of a language"):
            self.install(Hub(), ["../evil"])
        with self.assertRaisesRegex(subtext.InstallError, "at least one"):
            self.install(Hub(), [])

    def test_no_network_and_rate_limit_are_plain(self):
        def offline(url):
            raise OSError("down")
        with self.assertRaisesRegex(subtext.InstallError, "Could not reach GitHub"):
            self.install(Hub(fail=offline))

        def limited(url):
            return Response(b"", 403, {"X-RateLimit-Remaining": "0"})
        with self.assertRaisesRegex(subtext.InstallError, "limit on requests"):
            self.install(Hub(fail=limited))

    def test_stop_changes_nothing(self):
        self.cancelled.set()
        with self.assertRaises(subtext.Cancelled):
            self.install(Hub(), ["eng"])
        self.assertEqual(subtext.tess_installed(self.data), [])

    def test_check_for_update_compares_git_shas_and_remove_deletes_only_subtexts_copy(self):
        self.install(Hub(), ["eng", "fra"])
        self.assertEqual(subtext.check_languages(self.data, Hub())["outdated"], [])
        newer = Hub(fast={"eng.traineddata": ENG + b"new", "fra.traineddata": FRA})
        checked = subtext.check_languages(self.data, newer)
        self.assertEqual((checked["checked"], checked["outdated"]), (2, ["eng"]))
        self.assertEqual(subtext.remove_languages(self.data, ["eng", "nothere"]), {"removed": ["eng"]})
        self.assertEqual([entry["code"] for entry in subtext.tess_installed(self.data)], ["fra"])
        self.assertNotIn("eng", json.loads((self.data / "tesseract" / "installed.json").read_text())["languages"])
        with self.assertRaises(subtext.InstallError):
            subtext.remove_languages(self.data, ["../../x"])

    def test_a_hand_installed_file_is_current_when_it_matches_either_set(self):
        folder = self.data / "tesseract" / "tessdata"
        folder.mkdir(parents=True)
        (folder / "eng.traineddata").write_bytes(ENG + b"best")
        self.assertEqual(subtext.check_languages(self.data, Hub())["outdated"], [])
        (folder / "eng.traineddata").write_bytes(b"old copy")
        self.assertEqual(subtext.check_languages(self.data, Hub())["outdated"], ["eng"])


class ReadingTests(Case):
    def read(self, language, data):
        commands = []

        def run(command, cancelled, environment=None, on_line=None):
            commands.append(list(command))
            return "text\f"
        picture = type("Picture", (), {"save": lambda self, name: Path(name).write_bytes(b"png")})()
        with patch.object(subtext, "run_cancellable", side_effect=run):
            subtext.read_pictures([picture], "/usr/bin/tesseract", language, str(self.root), threading.Event(), lambda done: None,
                                  tessdata=subtext.tessdata_for(data, language))
        return commands[0]

    def test_tessdata_dir_is_passed_only_for_a_language_in_subtexts_folder(self):
        self.install(Hub(), ["fra"])
        own = str(self.data / "tesseract" / "tessdata")
        inside = self.read("fra", self.data)
        self.assertEqual(inside[inside.index("--tessdata-dir") + 1], own)
        self.assertNotIn("--tessdata-dir", self.read("deu", self.data))
        self.assertNotIn("--tessdata-dir", self.read("fra", None))
        self.assertEqual(subtext.tessdata_for(self.data, "fra"), own)
        self.assertEqual(subtext.tessdata_for(self.data, "../fra"), "")

    def test_list_langs_merges_the_system_languages_with_subtexts_folder(self):
        self.install(Hub(), ["fra", "script/Latin"])
        asked = []

        def run(command, **_):
            asked.append(list(command))
            if "--list-langs" in command:
                text = 'List of available languages in "/own" (2):\nfra\nscript/Latin\nosd\n' if "--tessdata-dir" in command \
                    else 'List of available languages in "/usr/share" (3):\neng\nosd\ndeu\n'
                return subprocess.CompletedProcess(command, 0, text, "")
            return subprocess.CompletedProcess(command, 0, "tesseract 5.5.0\n leptonica", "")

        class Host:
            data_folder = self.data
            memory = {}
        with patch.object(subtext.subprocess, "run", side_effect=run), patch.object(subtext, "program", side_effect=lambda name, chosen="", folders=None: "/usr/bin/tesseract" if name == "tesseract" else ""):
            found = subtext.tools({}, {}, Host())
        self.assertEqual(found["languages"], ["deu", "eng", "fra"])
        self.assertEqual(found["version"], "5.5.0")
        listed = [command for command in asked if "--list-langs" in command]
        self.assertEqual(listed[1][-2:], ["--tessdata-dir", str(self.data / "tesseract" / "tessdata")])
        self.assertEqual([entry["code"] for entry in found["tessdata"]["languages"]], ["fra", "script/Latin"])

    def test_without_subtexts_languages_only_the_system_is_asked(self):
        asked = []

        def run(command, **_):
            asked.append(list(command))
            return subprocess.CompletedProcess(command, 0, 'List of available languages in "/x" (1):\neng\n' if "--list-langs" in command else "tesseract 4.1.1", "")

        class Host:
            data_folder = self.data
            memory = {}
        with patch.object(subtext.subprocess, "run", side_effect=run), patch.object(subtext, "program", side_effect=lambda name, chosen="", folders=None: "/usr/bin/tesseract" if name == "tesseract" else ""):
            found = subtext.tools({}, {}, Host())
        self.assertEqual(found["languages"], ["eng"])
        self.assertEqual(len([command for command in asked if "--list-langs" in command]), 1)

    def test_read_track_reads_from_subtexts_folder_for_its_language(self):
        self.install(Hub(), ["fra"])
        seen = {}

        class Host:
            data_folder = self.data
            memory = {}
            cancelled = threading.Event()

            def report(self, *_):
                pass
        host = Host()
        found = {"ffmpeg": "/f", "ffprobe": "/p", "tesseract": "/usr/bin/tesseract", "languages": ["eng", "fra"], "version": "5.5.0",
                 "seconv": "", "seconvVersion": "", "nocrDatabase": "", "defaultFolder": ""}
        with patch.object(subtext, "tools", return_value=found), patch.object(subtext, "run_cancellable"), \
                patch.object(subtext, "pgs_events", return_value=[{"start": 0, "end": 1, "images": []}]), \
                patch.object(subtext, "read_pictures", side_effect=lambda *args, **kwargs: seen.update(tessdata=args[-1]) or []):
            (self.root / "v.mkv").write_bytes(b"x")
            with patch.object(Path, "read_bytes", return_value=b""):
                try:
                    subtext.read_track({"path": str(self.root / "v.mkv"), "index": 1, "kind": "PGS", "language": "fre", "folder": str(self.root)}, host)
                except RuntimeError:
                    pass  # No text comes of an empty picture list; what matters is how Tesseract was called.
        self.assertEqual(seen.get("tessdata"), str(self.data / "tesseract" / "tessdata"))


class LinuxTests(unittest.TestCase):
    def distro(self, **release):
        return subtext.linux_distribution(release)

    def test_each_family_gets_its_command(self):
        cases = [({"ID": "arch"}, "sudo pacman -S tesseract tesseract-data-eng"),
                 ({"ID": "manjaro", "ID_LIKE": "arch"}, "sudo pacman -S tesseract tesseract-data-eng"),
                 ({"ID": "endeavouros", "ID_LIKE": "arch"}, "sudo pacman -S tesseract tesseract-data-eng"),
                 ({"ID": "cachyos", "ID_LIKE": "arch"}, "sudo pacman -S tesseract tesseract-data-eng"),
                 ({"ID": "debian"}, "sudo apt install tesseract-ocr"),
                 ({"ID": "ubuntu", "ID_LIKE": "debian"}, "sudo apt install tesseract-ocr"),
                 ({"ID": "linuxmint", "ID_LIKE": "ubuntu debian"}, "sudo apt install tesseract-ocr"),
                 ({"ID": "pop", "ID_LIKE": "ubuntu debian"}, "sudo apt install tesseract-ocr"),
                 ({"ID": "fedora"}, "sudo dnf install tesseract"),
                 ({"ID": "rocky", "ID_LIKE": "rhel centos fedora"}, "sudo dnf install tesseract"),
                 ({"ID": "opensuse-tumbleweed", "ID_LIKE": "opensuse suse"}, "sudo zypper install tesseract-ocr"),
                 ({"ID": "opensuse-leap", "ID_LIKE": "suse opensuse"}, "sudo zypper install tesseract-ocr"),
                 ({"ID": "alpine"}, "sudo apk add tesseract-ocr")]
        for release, command in cases:
            self.assertEqual(self.distro(**release)["command"], command, release)

    def test_an_unknown_id_follows_id_like(self):
        self.assertEqual(self.distro(ID="garuda-spin", ID_LIKE="arch")["family"], "arch")
        self.assertEqual(self.distro(ID="zorin", ID_LIKE="ubuntu")["family"], "debian")
        self.assertEqual(self.distro(ID="mystery", ID_LIKE="mystery other fedora")["family"], "fedora")
        self.assertEqual(self.distro(ID="nobara", ID_LIKE="rhel centos fedora")["family"], "fedora")

    def test_unknown_and_sealed_systems_get_no_command(self):
        for release in ({"ID": "plan9"}, {}, {"ID": "bazzite", "ID_LIKE": "fedora"}, {"ID": "fedora", "VARIANT_ID": "silverblue"}, {"ID": "nixos"}):
            found = self.distro(**release)
            self.assertEqual((found["family"], found["command"]), ("", ""), release)
        self.assertTrue(self.distro(ID="bazzite", ID_LIKE="fedora")["sealed"])

    def test_language_package_names_per_family(self):
        self.assertEqual(self.distro(ID="arch")["language"].format(code="fra"), "tesseract-data-fra")
        self.assertEqual(self.distro(ID="debian")["language"].format(code="fra"), "tesseract-ocr-fra")
        self.assertEqual(self.distro(ID="fedora")["language"].format(code="fra"), "tesseract-langpack-fra")
        self.assertEqual(self.distro(ID="alpine")["language"].format(code="fra"), "tesseract-ocr-data-fra")
        self.assertEqual(self.distro(ID="opensuse")["language"], "")

    def test_os_release_is_read_with_quotes(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "os-release"
            path.write_text('NAME="Arch Linux"\nPRETTY_NAME="Arch Linux"\nID=arch\n# comment\nID_LIKE="x y"\n', encoding="utf-8")
            found = subtext.read_os_release(path)
        self.assertEqual((found["ID"], found["PRETTY_NAME"], found["ID_LIKE"]), ("arch", "Arch Linux", "x y"))
        self.assertEqual(subtext.read_os_release("/nonexistent/os-release"), {})

    def test_linux_has_no_one_click_install(self):
        state = subtext.tess_state(None, "", "linux", {"ID": "arch"}, {"installer": "", "languages": []})
        self.assertEqual((state["system"], state["oneClick"], state["linux"]["family"]), ("linux", False, "arch"))
        with self.assertRaisesRegex(RuntimeError, "Subtext can't install Tesseract on Linux"):
            class Host:
                data_folder = Path(tempfile.gettempdir())
                memory = {}
                cancelled = threading.Event()

                def report(self, *_):
                    pass
            with patch.object(subtext.sys, "platform", "linux"), patch.object(subtext, "tools", return_value={"tesseract": ""}):
                subtext.action("tess-install-program", {}, Host())


class WindowsTests(Case):
    ENV = {"LocalAppData": r"C:\Users\me\AppData\Local", "ProgramFiles": r"C:\Program Files"}

    def test_the_command_line_is_silent_per_user_and_ends_with_an_unquoted_folder(self):
        folder = r"C:\Users\Ann Lee\AppData\Local\Programs\Tesseract-OCR"
        command = subtext.installer_command(r"C:\Temp\tesseract-ocr-w64-setup-5.4.0.20240606.exe", folder)
        self.assertEqual(command, '"C:\\Temp\\tesseract-ocr-w64-setup-5.4.0.20240606.exe" /S /CurrentUser /D=' + folder)
        self.assertTrue(command.endswith("/D=" + folder))
        self.assertNotIn('"', command.split("/D=")[1])
        self.assertIn("/AllUsers", subtext.installer_command("a.exe", folder, True))

    def test_the_default_folder_is_the_one_program_searches(self):
        self.assertEqual(Path(subtext.windows_install_folder(self.ENV)), Path(r"C:\Users\me\AppData\Local") / "Programs" / "Tesseract-OCR")
        self.assertEqual(subtext.installer_target("", self.ENV), (subtext.windows_install_folder(self.ENV), False))

    def test_an_update_goes_where_tesseract_is_and_for_all_users_under_program_files(self):
        shared = str(Path(r"C:\Program Files") / "Tesseract-OCR" / "tesseract.exe")
        folder, everyone = subtext.installer_target(shared, self.ENV)
        self.assertEqual((Path(folder), everyone), (Path(shared).parent, True))
        mine = str(Path(r"C:\Users\me\AppData\Local") / "Programs" / "Tesseract-OCR" / "tesseract.exe")
        self.assertEqual(subtext.installer_target(mine, self.ENV)[1], False)
        other = str(Path("D:/tools/tess/tesseract.exe"))
        self.assertEqual(subtext.installer_target(other, self.ENV)[0], subtext.windows_install_folder(self.ENV))

    def test_the_newest_installer_wins_and_github_is_the_fallback(self):
        github = subtext.find_installer(Hub(site=["tesseract-ocr-w64-setup-5.4.0.20240606.exe", "tesseract-ocr-w64-setup-5.3.4.20240503.exe",
                                                  "tesseract-ocr-w64-setup-5.4.0.20240519-1-ga5ff320e.exe"]))
        self.assertEqual([(entry["source"], entry["version"]) for entry in github], [("GitHub", "5.4.0.20240606")])
        newer = subtext.find_installer(Hub(site=["tesseract-ocr-w64-setup-5.5.0.20250101.exe", "tesseract-ocr-w64-setup-5.4.0.20240606.exe"]))
        self.assertEqual([(entry["source"], entry["version"]) for entry in newer], [("Mannheim", "5.5.0.20250101"), ("GitHub", "5.4.0.20240606")])
        self.assertTrue(newer[0]["url"].startswith(subtext.UB_SITE))
        down = Hub(fail=lambda url: Response(b"", 500) if url == subtext.UB_SITE else Hub()(url))
        self.assertEqual(subtext.find_installer(down)[0]["source"], "GitHub")
        no_github = Hub(fail=lambda url: Response(b"", 500) if "api.github" in url else Hub(site=["tesseract-ocr-w64-setup-5.5.0.20250101.exe"])(url))
        self.assertEqual(subtext.find_installer(no_github)[0]["source"], "Mannheim")
        with self.assertRaises(subtext.InstallError):
            subtext.find_installer(Hub(fail=lambda url: Response(b"", 500)))

    def run_install(self, hub, status="Valid", code=0, create=True, platform="win32", current=""):
        commands, folder = [], self.root / "Programs" / "Tesseract-OCR"
        environment = {"LocalAppData": str(self.root), "ProgramFiles": str(self.root / "pf")}

        class Process:
            def __init__(self, command, **_):
                commands.append(command)
                if create and code == 0:
                    folder.mkdir(parents=True, exist_ok=True)
                    (folder / "tesseract.exe").write_text("x")

            def wait(self, timeout=None):
                return code

        with patch.object(subtext, "authenticode_status", return_value=status), patch.object(subtext.subprocess, "Popen", Process), \
                patch.object(subtext, "tesseract_version", return_value="5.4.0.20240606"):
            try:
                result = subtext.install_tesseract_windows(self.data, current, self.cancelled, self.report, hub, platform, environment)
            finally:
                self.commands = commands
        return result, folder

    def test_a_full_install_downloads_checks_runs_and_verifies(self):
        result, folder = self.run_install(Hub())
        self.assertEqual(len(self.commands), 1)
        self.assertTrue(self.commands[0].endswith("/S /CurrentUser /D=" + str(folder)), self.commands[0])
        self.assertEqual((result["version"], result["release"]), ("5.4.0.20240606", "5.4.0.20240606"))
        self.assertTrue(any("Windows may ask for permission" in text for text, _ in self.reports))
        self.assertEqual(list((self.data / "tesseract").glob(".staging-*")), [])

    def test_a_broken_signature_is_not_run_and_an_unsigned_installer_is(self):
        with self.assertRaisesRegex(subtext.InstallError, "signature is not valid \\(HashMismatch\\)"):
            self.run_install(Hub(), status="HashMismatch")
        self.assertEqual(self.commands, [])
        with self.assertRaisesRegex(subtext.InstallError, "NotTrusted"):
            self.run_install(Hub(), status="NotTrusted")
        self.assertEqual(self.run_install(Hub(), status="NotSigned")[0]["signature"], "NotSigned")
        self.assertEqual(self.run_install(Hub(), status="")[0]["signature"], "")

    def test_the_signature_is_asked_of_powershell_only_on_windows(self):
        self.assertEqual(subtext.authenticode_status("a.exe", "linux"), "")
        seen = []
        with patch.object(subtext.subprocess, "run", side_effect=lambda command, **_: seen.append(command) or subprocess.CompletedProcess(command, 0, "Valid\r\n", "")):
            self.assertEqual(subtext.authenticode_status("C:\\it's.exe", "win32"), "Valid")
        self.assertIn("Get-AuthenticodeSignature -LiteralPath 'C:\\it''s.exe'", seen[0][-1])

    def test_a_size_mismatch_stops_before_anything_runs(self):
        hub = Hub()
        original = hub.__call__
        with self.assertRaisesRegex(subtext.InstallError, "incomplete or damaged"):
            self.run_install(lambda url, stream=False, api=False: Response(b"short") if url.endswith(".exe") else original(url, stream, api))
        self.assertEqual(self.commands, [])

    def test_a_declined_permission_prompt_gets_a_plain_message(self):
        with self.assertRaisesRegex(subtext.InstallError, "stopped with code 2.*say yes"):
            self.run_install(Hub(), code=2)
        with self.assertRaisesRegex(subtext.InstallError, "does not run from"):
            self.run_install(Hub(), create=False)

    def test_the_newer_site_build_falls_back_to_githubs_when_it_cannot_be_downloaded(self):
        hub = Hub(site=["tesseract-ocr-w64-setup-5.5.0.20250101.exe"])
        original = hub.__call__
        result, _ = self.run_install(lambda url, stream=False, api=False: Response(b"", 500) if "mannheim.de/tesseract/tesseract-ocr-w64" in url else original(url, stream, api))
        self.assertEqual(result["release"], "5.4.0.20240606")

    def test_the_update_check_compares_the_installed_version_with_the_newest(self):
        found = {"tesseract": "C:/t/tesseract.exe", "version": "5.3.3.20231005"}
        check = subtext.check_program(found, Hub(), "win32")
        self.assertEqual((check["kind"], check["latest"], check["installed"], check["newer"]), ("windows", "5.4.0.20240606", "5.3.3.20231005", True))
        self.assertFalse(subtext.check_program({**found, "version": "5.4.0.20240606"}, Hub(), "win32")["newer"])
        self.assertFalse(subtext.check_program({"tesseract": ""}, Hub(), "win32")["newer"])

    def test_install_from_files_runs_a_downloaded_installer_and_copies_languages(self):
        installer = self.root / "tesseract-ocr-w64-setup-5.4.0.20240606.exe"
        installer.write_bytes(b"MZ" * 50)
        language = self.root / "deu.traineddata"
        language.write_bytes(b"deu" * 50)
        script = self.root / "Cyrillic.traineddata"
        script.write_bytes(b"cyr" * 50)
        ran = []
        with patch.object(subtext, "install_windows", side_effect=lambda *args: ran.append(args) or {"program": "p", "version": "5.4.0", "signature": ""}):
            done = subtext.install_tess_files(self.data, [installer, language, script], self.cancelled, self.report, "win32", "", {"LocalAppData": str(self.root)})
        self.assertEqual(Path(ran[0][0]), installer)
        self.assertEqual(done["languages"], ["deu", "script/Cyrillic"])
        self.assertTrue((self.data / "tesseract" / "tessdata" / "script" / "Cyrillic.traineddata").is_file())

    def test_the_installer_is_refused_off_windows(self):
        installer = self.root / "tesseract-ocr-w64-setup-5.4.0.20240606.exe"
        installer.write_bytes(b"MZ")
        with self.assertRaisesRegex(subtext.InstallError, "is for Windows"):
            subtext.install_tess_files(self.data, [installer], self.cancelled, self.report, "linux")


class MacTests(Case):
    def test_homebrew_is_found_on_path_or_where_it_installs(self):
        with patch.object(subtext.shutil, "which", return_value="/opt/homebrew/bin/brew"):
            self.assertEqual(subtext.brew_program(), "/opt/homebrew/bin/brew")
        with patch.object(subtext.shutil, "which", return_value=None), patch.object(Path, "is_file", lambda self: str(self) == "/usr/local/bin/brew"):
            self.assertEqual(subtext.brew_program(), "/usr/local/bin/brew")
        with patch.object(subtext.shutil, "which", return_value=None), patch.object(Path, "is_file", return_value=False):
            self.assertEqual(subtext.brew_program(), "")

    def test_with_homebrew_the_state_is_one_click_and_without_it_is_not(self):
        downloads = {"installer": "", "languages": []}
        with patch.object(subtext, "brew_program", return_value="/opt/homebrew/bin/brew"):
            self.assertTrue(subtext.tess_state(None, "", "darwin", None, downloads)["oneClick"])
        with patch.object(subtext, "brew_program", return_value=""):
            state = subtext.tess_state(None, "", "darwin", None, downloads)
            self.assertEqual((state["system"], state["oneClick"], state["brew"]), ("macos", False, ""))

    def test_install_and_update_run_brew_in_the_background_with_its_output_as_progress(self):
        ran = []

        def run(command, cancelled, environment=None, on_line=None):
            ran.append((list(command), environment))
            on_line("==> Downloading tesseract")
            on_line("\x1b[34m==>\x1b[0m Pouring tesseract--5.5.0.arm64_sonoma.bottle.tar.gz")
            return ""
        with patch.object(subtext, "run_cancellable", side_effect=run), patch.object(subtext, "program", return_value="/opt/homebrew/bin/tesseract"), \
                patch.object(subtext, "tesseract_version", return_value="5.5.0"):
            done = subtext.install_tesseract_brew(self.cancelled, self.report, False, "/opt/homebrew/bin/brew")
            subtext.install_tesseract_brew(self.cancelled, self.report, True, "/opt/homebrew/bin/brew")
        self.assertEqual(ran[0][0], ["/opt/homebrew/bin/brew", "install", "tesseract"])
        self.assertEqual(ran[1][0], ["/opt/homebrew/bin/brew", "upgrade", "tesseract"])
        self.assertEqual(done["version"], "5.5.0")
        self.assertIn(("==> Downloading tesseract", None), self.reports)
        self.assertIn(("==> Pouring tesseract--5.5.0.arm64_sonoma.bottle.tar.gz", None), self.reports)

    def test_stop_ends_brew_and_a_failure_is_plain(self):
        with patch.object(subtext, "run_cancellable", side_effect=subtext.Cancelled()):
            with self.assertRaises(subtext.Cancelled):
                subtext.install_tesseract_brew(self.cancelled, self.report, False, "/b/brew")
        with patch.object(subtext, "run_cancellable", side_effect=RuntimeError("brew failed: Error: No such file")):
            with self.assertRaisesRegex(subtext.InstallError, "Homebrew could not finish: Error: No such file"):
                subtext.install_tesseract_brew(self.cancelled, self.report, False, "/b/brew")
        with self.assertRaisesRegex(subtext.InstallError, "Homebrew was not found"):
            subtext.install_tesseract_brew(self.cancelled, self.report, False, "")

    def test_the_update_check_asks_brew_outdated(self):
        def run(command, **_):
            self.assertEqual(command, ["/b/brew", "outdated", "--verbose", "tesseract"])
            return subprocess.CompletedProcess(command, 0, "tesseract (5.4.1) < 5.5.0\n", "")
        with patch.object(subtext.subprocess, "run", side_effect=run):
            self.assertEqual(subtext.brew_outdated("/b/brew"), {"latest": "5.5.0", "installed": "5.4.1", "newer": True})
        with patch.object(subtext.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, "", "")):
            self.assertFalse(subtext.brew_outdated("/b/brew")["newer"])
        with patch.object(subtext, "brew_program", return_value="/b/brew"), patch.object(subtext, "brew_outdated", return_value={"latest": "5.5.0", "installed": "5.4.1", "newer": True}):
            self.assertEqual(subtext.check_program({"tesseract": "/b/tesseract", "version": "5.4.1"}, None, "darwin")["kind"], "brew")


class FilesTests(Case):
    def test_traineddata_files_are_installed_and_listed(self):
        fra = self.root / "fra.traineddata"
        fra.write_bytes(b"fra" * 100)
        done = subtext.install_tess_files(self.data, [fra], self.cancelled, self.report, "linux")
        self.assertEqual(done["languages"], ["fra"])
        self.assertEqual([entry["code"] for entry in subtext.tess_installed(self.data)], ["fra"])
        self.assertEqual(subtext.tessdata_for(self.data, "fra"), str(self.data / "tesseract" / "tessdata"))
        # A file installed by hand is not marked fast or best.
        self.assertEqual(subtext.tess_installed(self.data)[0]["quality"], "")

    def test_unknown_empty_and_missing_files_are_explained(self):
        junk = self.root / "notes.txt"
        junk.write_text("x")
        empty = self.root / "eng.traineddata"
        empty.write_bytes(b"")
        for path, message in ((junk, "can't tell what notes.txt is"), (empty, "is empty"), (self.root / "gone.traineddata", "was not found")):
            with self.assertRaisesRegex(subtext.InstallError, message):
                subtext.install_tess_files(self.data, [path], self.cancelled, self.report, "linux")
        with self.assertRaisesRegex(subtext.InstallError, "No file was chosen"):
            subtext.install_tess_files(self.data, [], self.cancelled, self.report, "linux")
        self.assertEqual(subtext.tess_installed(self.data), [])

    def test_downloads_detection_offers_the_installer_on_windows_and_language_files_everywhere(self):
        downloads = self.root / "Downloads"
        downloads.mkdir()
        (downloads / "tesseract-ocr-w64-setup-5.4.0.20240606.exe").write_bytes(b"MZ")
        (downloads / "tesseract-ocr-w64-setup-5.3.0 (1).exe").write_bytes(b"MZ")
        (downloads / "fra.traineddata").write_bytes(b"x")
        (downloads / "empty.traineddata").write_bytes(b"")
        (downloads / "notes.txt").write_text("x")
        os.utime(downloads / "tesseract-ocr-w64-setup-5.3.0 (1).exe", (1, 1))
        windows = subtext.tess_downloads("win32", [downloads])
        self.assertEqual(Path(windows["installer"]).name, "tesseract-ocr-w64-setup-5.4.0.20240606.exe")
        self.assertEqual([Path(path).name for path in windows["languages"]], ["fra.traineddata"])
        linux = subtext.tess_downloads("linux", [downloads])
        self.assertEqual((linux["installer"], len(linux["languages"])), ("", 1))
        # What Subtext already has is not offered again.
        self.install(Hub(), ["fra"])
        state = subtext.tess_state(self.data, "", "linux", {"ID": "arch"}, linux)
        self.assertEqual(state["downloads"]["languages"], [])

    def test_worker_actions_report_failures_in_words_and_translate_them(self):
        said = []

        class Host:
            data_folder = self.data
            cancelled = threading.Event()
            memory = {}

            def report(host, text, fraction=None):
                said.append((text, fraction))

            def tr(host, text, count=None):
                return {"Choose at least one language.": "Choisissez au moins une langue.",
                        "Installed": "Installé", "Looking up the languages": "Recherche des langues"}.get(text, text)
        try:
            with patch.object(subtext, "http_get", Hub()):
                with self.assertRaisesRegex(RuntimeError, "Choisissez au moins une langue"):
                    subtext.action("tess-install-languages", {"languages": []}, Host())
                done = json.loads(subtext.action("tess-install-languages", {"languages": ["fra"], "quality": "fast"}, Host()))
                self.assertEqual(done["languages"], ["fra"])
                self.assertIn(("Recherche des langues", 0.02), said)
                self.assertEqual(said[-1], ("Installé", 1))
                listed = json.loads(subtext.action("tess-languages", {"defaultLanguage": "fr", "fallbackLanguage": "mediaflo"}, Host()))
                self.assertEqual(listed["preselected"], ["osd"])
                self.assertEqual(json.loads(subtext.action("tess-remove-languages", {"languages": ["fra"]}, Host())), {"removed": ["fra"]})
        finally:
            subtext.use_host(None)


@unittest.skipUnless(os.environ.get("TESS_NETWORK") == "1", "set TESS_NETWORK=1 to download eng from GitHub")
class RealNetworkTests(unittest.TestCase):
    def test_the_real_download_reads_text_with_tessdata_dir(self):
        tesseract = shutil.which("tesseract")
        if not tesseract:
            self.skipTest("no tesseract on this machine")
        from PySide6.QtGui import QColor, QFont, QGuiApplication, QImage, QPainter
        QGuiApplication.instance() or QGuiApplication([])
        with tempfile.TemporaryDirectory() as folder:
            data = Path(folder)
            reports = []
            done = subtext.install_languages(data, ["eng"], "fast", threading.Event(), lambda text, fraction=None: reports.append((text, fraction)))
            self.assertEqual(done["languages"], ["eng"])
            self.assertGreater((data / "tesseract" / "tessdata" / "eng.traineddata").stat().st_size, 3_000_000)
            self.assertEqual(subtext.check_languages(data)["outdated"], [])
            image = QImage(560, 90, QImage.Format.Format_RGB32)
            image.fill(QColor("white"))
            painter = QPainter(image)
            painter.setPen(QColor("black"))
            painter.setFont(QFont("DejaVu Sans", 30))
            painter.drawText(20, 60, "Where are you going?")
            painter.end()
            picture = Path(folder) / "line.png"
            image.save(str(picture))
            tessdata = subtext.tessdata_for(data, "eng")
            self.assertTrue(tessdata)
            said = subprocess.run([tesseract, str(picture), "stdout", "-l", "eng", "--psm", "6", "--tessdata-dir", tessdata],
                                  capture_output=True, text=True, timeout=60).stdout
            self.assertIn("where are you going", subtext.tidy(said).lower())
            print("\nReal read with Subtext's own tessdata:", repr(subtext.tidy(said)), "·", len(reports), "progress reports")


try:
    from PySide6.QtCore import QPointF, QSettings, Qt
    from PySide6.QtGui import QGuiApplication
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
class SettingsTests(unittest.TestCase):
    BASE = "ffmpeg: '', ffprobe: '', seconv: '', seconvVersion: '', nocrDatabase: ''"
    ARCH = ("{ system: 'linux', brew: '', oneClick: false, guide: 'https://tesseract-ocr.github.io/tessdoc/Installation.html', linux: { id: 'arch', "
            "name: 'Arch Linux', family: 'arch', command: 'sudo pacman -S tesseract tesseract-data-eng', language: 'tesseract-data-{code}' }, "
            "downloads: { installer: '', languages: ['/d/fra.traineddata'] } }")

    def setUp(self):
        QApplication.instance() or QApplication([])
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        state_root = patch("mediaflo.appsettings.state_root", return_value=self.root / "state")
        state_root.start()
        self.addCleanup(state_root.stop)
        settings = QSettings(str(self.root / "settings.ini"), QSettings.Format.IniFormat)
        self.dialog = TranscoderDialog(load_plugin(HERE), settings)
        self.addCleanup(self.dialog.close_for_shutdown)
        self.dialog.resize(900, 1100)
        self.dialog.show()
        QTest.qWait(80)
        self.top = self.dialog.view.rootObject()
        self.qml = next((item for item in walk(self.top) if item.property("job") is not None), self.top)
        if not self.evaluate("root.supported"):
            self.skipTest("Subtext isn't supported here.")
        self.evaluate("root.showSettings = true")
        QTest.qWait(50)

    def evaluate(self, expression):
        value = QQmlExpression(QQmlEngine.contextForObject(self.qml), self.qml, expression).evaluate()[0]
        return value.toVariant() if hasattr(value, "toVariant") else value

    def item(self, name):
        return next((item for item in walk(self.top) if item.objectName() == name), None)

    def shown(self, name):
        item = self.item(name)
        return item is not None and bool(item.isVisible())

    def tools(self, tesseract="", setup=None, extra=""):
        setup = setup or self.ARCH
        self.evaluate("root.toolInfo = ({ %s, tesseract: '%s', version: '%s', languages: %s, tessdata: { folder: '/d/tessdata', languages: [], quality: 'fast' }, "
                      "tesseractSetup: %s %s })" % (self.BASE, tesseract, "5.5.0" if tesseract else "", "['eng']" if tesseract else "[]", setup, extra))
        QTest.qWait(60)

    def test_missing_on_linux_shows_the_steps_the_command_and_a_copy_button(self):
        self.tools()
        self.assertTrue(self.shown("tesseractHelp"))
        text = self.item("tesseractHelp").property("text")
        self.assertIn("Open a terminal", text)
        self.assertIn("Copy", text)
        self.assertEqual(self.item("tesseractCommand").property("text"), "sudo pacman -S tesseract tesseract-data-eng")
        self.assertIn("tesseract-data-&lt;code&gt;", self.item("tesseractSystemNote").property("text"))
        self.assertTrue(self.shown("tesseractCopyButton"))
        self.assertTrue(self.shown("tesseractRecheckButton"))
        self.assertFalse(self.shown("tesseractInstallButton"))
        self.assertTrue(self.shown("tesseractFilesButton"))
        self.assertEqual(self.item("tesseractDownloadsButton").property("text"), "Install fra.traineddata from Downloads")
        self.assertEqual(self.item("tesseractStatus").property("text"), "Tesseract was not found.")

    def test_the_copy_button_puts_the_command_on_the_clipboard(self):
        self.tools()
        QGuiApplication.clipboard().setText("")
        button = self.item("tesseractCopyButton")
        center = button.mapToScene(QPointF(button.width() / 2, button.height() / 2)).toPoint()
        QTest.mouseClick(self.top.window(), Qt.MouseButton.LeftButton, pos=center)
        QTest.qWait(60)
        self.assertEqual(QGuiApplication.clipboard().text(), "sudo pacman -S tesseract tesseract-data-eng")

    def test_windows_and_mac_get_their_one_click_buttons_and_steps(self):
        self.tools(setup="{ system: 'windows', brew: '', oneClick: true, linux: {}, downloads: { installer: 'C:/d/tesseract-ocr-w64-setup-5.4.0.20240606.exe', languages: [] } }")
        self.assertEqual(self.item("tesseractInstallButton").property("text"), "Download and install Tesseract")
        self.assertIn("Windows may ask for permission", self.item("tesseractHelp").property("text"))
        self.assertFalse(self.shown("tesseractCommandRow"))
        self.assertEqual(self.item("tesseractDownloadsButton").property("text"), "Install tesseract-ocr-w64-setup-5.4.0.20240606.exe from Downloads")
        self.tools(setup="{ system: 'macos', brew: '/opt/homebrew/bin/brew', oneClick: true, linux: {}, downloads: { installer: '', languages: [] } }")
        self.assertEqual(self.item("tesseractInstallButton").property("text"), "Install with Homebrew")
        self.assertFalse(self.shown("tesseractCommandRow"))
        self.tools(setup="{ system: 'macos', brew: '', oneClick: false, linux: {}, downloads: { installer: '', languages: [] } }")
        self.assertFalse(self.shown("tesseractInstallButton"))
        self.assertTrue(self.shown("tesseractCommandRow"))
        self.assertIn("brew.sh", self.item("tesseractHelp").property("text"))
        self.assertIn("Homebrew/install", self.item("tesseractCommand").property("text"))

    def test_installed_shows_the_status_check_and_languages_but_not_the_install_steps(self):
        self.tools("/usr/bin/tesseract")
        self.assertFalse(self.shown("tesseractHelp"))
        self.assertFalse(self.shown("tesseractCommandRow"))
        self.assertTrue(self.shown("tesseractCheckButton"))
        self.assertEqual(self.item("tesseractStatus").property("text"), "Found Tesseract 5.5.0 at /usr/bin/tesseract. Languages installed: eng.")
        self.assertFalse(self.shown("tesseractOld"))
        self.evaluate("root.toolInfo = Object.assign({}, root.toolInfo, { version: '3.05.02' })")
        QTest.qWait(40)
        self.assertTrue(self.shown("tesseractOld"))

    def test_the_language_manager_lists_ticks_filters_and_sizes_the_install(self):
        self.tools("/usr/bin/tesseract", extra=", installed: {}")
        self.assertFalse(self.shown("tesseractLanguageManager"))
        self.evaluate("root.tessManagerOpen = true")
        self.evaluate("root.tessList = [{code:'eng',name:'English',size:4113088},{code:'fra',name:'French',size:1130365},{code:'osd',name:'Orientation',size:10562727}]")
        self.evaluate("root.tessPicked = ({ fra: true })")
        QTest.qWait(60)
        self.assertTrue(self.shown("tesseractLanguageManager"))
        self.assertEqual(self.evaluate("root.tessRows.length"), 3)
        self.assertEqual(self.item("tessInstallSelected").property("text"), "Install selected (1.1 MB)")
        self.evaluate("root.tessFilter = 'fre'")
        self.assertEqual(self.evaluate("root.tessRows.map(r => r.code).join()"), "fra")
        self.evaluate("root.tessFilter = ''")
        self.evaluate("root.toolInfo = Object.assign({}, root.toolInfo, { tessdata: { folder: '/d', quality: 'fast', languages: [{code: 'eng', name: 'English', size: 4113088, quality: 'fast'}] } })")
        self.assertEqual(self.evaluate("root.tessRows[0].code + ':' + root.tessRows[0].installed"), "eng:true")
        self.assertEqual(self.evaluate("root.tessQuality"), "fast")
        self.evaluate("root.saveSetting('tessQuality', 'best')")
        QTest.qWait(40)
        self.assertEqual(self.evaluate("root.tessQuality"), "best")

    def test_about_credits_both_engines_and_the_language_data_with_their_versions(self):
        self.evaluate("root.toolInfo = ({ %s, tesseract: '/t', version: '5.5.6', languages: [], seconvVersion: '5.6.0' })" % self.BASE.replace("seconvVersion: '', ", ""))
        QTest.qWait(40)
        text = self.evaluate("tesseractCredit.text")
        for wanted in ("Tesseract OCR 5.5.6", "github.com/tesseract-ocr/tesseract", "Apache License 2.0", "nOCR in Subtitle Edit 5.6.0",
                       "github.com/SubtitleEdit/subtitleedit", "MIT License (Subtitle Edit 5 and later)", "Neither is included with Subtext; each is installed separately."):
            self.assertIn(wanted, text)
        data = self.evaluate("tessdataCredit.text")
        self.assertIn("github.com/tesseract-ocr/tessdata_fast", data)
        self.assertIn("tessdata_best", data)
        self.assertIn("Apache License 2.0", data)
        # Both are shown whichever engine is chosen.
        self.evaluate("root.saveSetting('ocrEngine', 'nocr')")
        QTest.qWait(40)
        self.assertIn("Tesseract OCR 5.5.6", self.evaluate("tesseractCredit.text"))
        self.assertIn("nOCR in Subtitle Edit 5.6.0", self.evaluate("tesseractCredit.text"))


if __name__ == "__main__":
    unittest.main()
