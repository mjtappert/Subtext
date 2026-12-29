"""One-click nOCR install: choosing the SeConv download for each system, checking what was downloaded, unpacking safely,
swapping in only after seconv runs, finding the installed copy first, installing from files and from Downloads, and
Stop. The network and GitHub are mocked; one real test runs with NOCR_NETWORK=1."""
import hashlib
import io
import json
import os
import sys
import tarfile
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))

import subtext  # noqa: E402

POSIX = sys.platform != "win32"
GOOD = '#!/bin/sh\necho \'{"name": "seconv", "version": "5.6.0"}\'\n'
OLD = '#!/bin/sh\necho \'{"name": "seconv", "version": "4.0.0"}\'\n'
BROKEN = "#!/bin/sh\nexit 3\n"
DATABASE = b"NOCR-database" * 100


def tar_bytes(files, links=()):
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w:gz") as bundle:
        for name, content in files.items():
            info = tarfile.TarInfo(name)
            info.size, info.mode = len(content), 0o755 if name.endswith("seconv") else 0o644
            bundle.addfile(info, io.BytesIO(content))
        for name, target in links:
            info = tarfile.TarInfo(name)
            info.type, info.linkname = tarfile.SYMTYPE, target
            bundle.addfile(info)
    return out.getvalue()


def zip_bytes(files):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as bundle:
        for name, content in files.items():
            bundle.writestr(name, content)
    return out.getvalue()


class Response:
    def __init__(self, body=b"", status=200, headers=None):
        self.body, self.status_code, self.headers = body, status, headers or {}
        self.text = body.decode("utf-8", "replace") if isinstance(body, bytes) else ""

    def json(self):
        return json.loads(self.body)

    def iter_content(self, size):
        for start in range(0, len(self.body), size):
            yield self.body[start:start + size]

    def close(self):
        pass


def release(archive=b"", name="SeConv-Linux-x64.tar.gz", digest=True, size=None, tag="5.6.0"):
    asset = {"name": name, "size": len(archive) if size is None else size, "browser_download_url": "https://example.test/" + name}
    if digest:
        asset["digest"] = "sha256:" + hashlib.sha256(archive).hexdigest()
    other = {"name": "SeConv-Windows-x64.zip", "size": 1, "browser_download_url": "https://example.test/w.zip"}
    return {"tag_name": tag, "assets": [other, asset]}


def blob_sha(content):
    return hashlib.sha1(b"blob %d\0" % len(content) + content).hexdigest()


class Net:
    """GitHub, as a function `get(url, stream, api)`."""
    def __init__(self, archive, latest=None, releases=None, database=DATABASE, listing=None, fail=None, **options):
        self.archive, self.requests = archive, []
        self.latest = latest if latest is not None else release(archive, **options)
        self.releases = releases or [self.latest]
        self.database = database
        self.listing = listing if listing is not None else [
            {"name": "Latin.nocr", "type": "file", "size": len(DATABASE), "sha": blob_sha(DATABASE)},
            {"name": "Cyrillic.nocr", "type": "file", "size": 10, "sha": "x"}, {"name": "README.md", "type": "file", "size": 1}]
        self.fail = fail

    def __call__(self, url, stream=False, api=False):
        self.requests.append(url)
        if self.fail:
            return self.fail(url)
        if url.endswith("/releases/latest"):
            return Response(json.dumps(self.latest).encode()) if self.latest else Response(b"{}", 404)
        if "/releases?" in url:
            return Response(json.dumps(self.releases).encode())
        if url.endswith("/contents/Ocr"):
            return Response(json.dumps(self.listing).encode())
        if url.startswith("https://example.test/"):
            return Response(self.archive)
        if url.endswith(".nocr"):
            return Response(self.database)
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

    def install(self, net, seconv=True, database="Latin"):
        return subtext.install_online(self.data, seconv, database, self.cancelled, self.report, net, "linux", "x86_64")

    def archive(self, program=GOOD, extra=None):
        return tar_bytes({"seconv": program.encode(), "libse.xml": b"<x/>", **(extra or {})})


class AssetTests(unittest.TestCase):
    def test_the_download_for_each_system_and_processor(self):
        wanted = {("linux", "x86_64"): "SeConv-Linux-x64.tar.gz", ("linux", "aarch64"): "SeConv-Linux-ARM64.tar.gz",
                  ("darwin", "arm64"): "SeConv-macOS-ARM64.zip", ("darwin", "x86_64"): "SeConv-macOS-x64.zip",
                  ("win32", "AMD64"): "SeConv-Windows-x64.zip", ("win32", "ARM64"): "SeConv-Windows-ARM64.zip"}
        everything = [{"name": name, "size": 1} for name in wanted.values()]
        for (platform, machine), name in wanted.items():
            self.assertEqual(subtext.seconv_asset_name(platform, machine), name)
            self.assertEqual(subtext.pick_asset({"assets": everything}, platform, machine)["name"], name)

    def test_names_match_without_case_and_a_missing_one_is_none(self):
        found = subtext.pick_asset({"assets": [{"name": "seconv-LINUX-X64.TAR.GZ"}, {"name": "SeConv-5.6-Linux-x64.tar.gz"}]}, "linux", "x86_64")
        self.assertEqual(found["name"], "seconv-LINUX-X64.TAR.GZ")
        self.assertIsNone(subtext.pick_asset({"assets": [{"name": "SeConv-Windows-x64.zip"}]}, "linux", "x86_64"))

    def test_an_unknown_system_or_processor_says_so(self):
        for platform, machine in (("freebsd13", "amd64"), ("linux", "riscv64"), ("linux", "i686"), ("win32", "")):
            with self.assertRaisesRegex(subtext.InstallError, "no SeConv download for"):
                subtext.seconv_asset_name(platform, machine)
        self.assertIn("no SeConv", subtext.install_state(None, "linux", "riscv64")["seconvAssetProblem"])


class DownloadTests(Case):
    @unittest.skipUnless(POSIX, "shell script stand-in")
    def test_a_good_download_installs_seconv_and_the_database(self):
        net = Net(self.archive())
        result = self.install(net)
        self.assertEqual((result["seconv"], result["seconvVersion"], result["databases"]), (True, "5.6.0", ["Latin.nocr"]))
        self.assertEqual(subtext.installed_seconv(self.data), str(self.data / "nocr" / "seconv" / "seconv"))
        self.assertEqual((self.data / "nocr" / "Latin.nocr").read_bytes(), DATABASE)
        self.assertTrue((self.data / "nocr" / "seconv" / "libse.xml").is_file())
        self.assertTrue(os.access(self.data / "nocr" / "seconv" / "seconv", os.X_OK))
        self.assertEqual(self.reports[-1][1], 1)
        self.assertEqual(list((self.data / "nocr").glob(".staging-*")), [])
        self.assertIn("api.github.com/repos/SubtitleEdit/subtitleedit/releases/latest", net.requests[0])
        self.assertIn("https://github.com/SubtitleEdit/subtitleedit/raw/main/Ocr/Latin.nocr", net.requests)

    def test_no_network_rate_limit_and_missing_asset_have_clear_messages(self):
        def offline(url):
            raise ConnectionError("down")
        with self.assertRaisesRegex(subtext.InstallError, "Could not reach GitHub"):
            self.install(Net(b"", fail=offline))
        limited = lambda url: Response(b'{"message": "API rate limit exceeded"}', 403, {"X-RateLimit-Remaining": "0"})
        with self.assertRaisesRegex(subtext.InstallError, "limit on requests"):
            self.install(Net(b"", fail=limited))
        windows_only = {"tag_name": "5", "assets": [{"name": "SeConv-Windows-x64.zip", "size": 1}]}
        with self.assertRaisesRegex(subtext.InstallError, "SeConv-Linux-x64.tar.gz, the SeConv for this computer"):
            self.install(Net(b"", latest=windows_only, releases=[windows_only]))
        self.assertFalse((self.data / "nocr" / "seconv").exists())

    @unittest.skipUnless(POSIX, "shell script stand-in")
    def test_a_release_the_latest_endpoint_skips_is_found_in_the_list(self):
        archive = self.archive()
        net = Net(archive, latest=False, releases=[{"tag_name": "x", "assets": []}, release(archive, tag="5.7.0-beta"), release(archive, tag="5.6.0")])
        net.latest = None
        self.assertEqual(self.install(net)["release"], "5.7.0-beta")

    @unittest.skipUnless(POSIX, "shell script stand-in")
    def test_size_and_checksum_mismatches_install_nothing_and_keep_the_old_copy(self):
        self.install(Net(self.archive()))
        before = (self.data / "nocr" / "seconv" / "seconv").read_text()
        with self.assertRaisesRegex(subtext.InstallError, "incomplete or damaged"):
            self.install(Net(self.archive(OLD), size=123))
        bad = release(self.archive(OLD))
        bad["assets"][1]["digest"] = "sha256:" + "0" * 64
        with self.assertRaisesRegex(subtext.InstallError, "checksum"):
            self.install(Net(self.archive(OLD), latest=bad))
        with self.assertRaisesRegex(subtext.InstallError, "checksum"):
            self.install(Net(self.archive(), listing=[{"name": "Latin.nocr", "type": "file", "size": len(DATABASE), "sha": "0" * 40}]), seconv=False)
        self.assertEqual((self.data / "nocr" / "seconv" / "seconv").read_text(), before)
        self.assertEqual(list((self.data / "nocr").glob(".staging-*")), [])

    @unittest.skipUnless(POSIX, "shell script stand-in")
    def test_a_download_without_a_digest_is_checked_by_size_alone(self):
        self.assertTrue(self.install(Net(self.archive(), digest=False))["seconv"])

    @unittest.skipUnless(POSIX, "shell script stand-in")
    def test_the_old_install_stays_until_the_new_seconv_runs(self):
        self.install(Net(self.archive()))
        old = self.data / "nocr" / "seconv" / "seconv"
        database = (self.data / "nocr" / "Latin.nocr").stat().st_mtime_ns
        for program, message in ((BROKEN, "does not run"), (OLD, "no nOCR")):
            with self.assertRaisesRegex(subtext.InstallError, message):
                self.install(Net(self.archive(program, {"x": b"1"})))
            self.assertEqual(old.read_text(), GOOD)
            self.assertEqual((self.data / "nocr" / "Latin.nocr").stat().st_mtime_ns, database)
        newer = GOOD.replace("5.6.0", "5.7.0")
        self.assertEqual(self.install(Net(self.archive(newer)))["seconvVersion"], "5.7.0")
        self.assertEqual(old.read_text(), newer)
        self.assertFalse((self.data / "nocr" / "seconv.old").exists())

    @unittest.skipUnless(POSIX, "shell script stand-in")
    def test_a_failed_seconv_check_leaves_the_database_alone_too(self):
        with self.assertRaises(subtext.InstallError):
            self.install(Net(self.archive(BROKEN)))
        self.assertEqual(list((self.data / "nocr").glob("*.nocr")), [])

    @unittest.skipUnless(POSIX, "shell script stand-in")
    def test_another_database_can_be_chosen_and_the_list_is_filtered(self):
        net = Net(self.archive())
        names = [entry["file"] for entry in subtext.list_databases(net)]
        self.assertEqual(names, ["Latin.nocr", "Cyrillic.nocr"])
        self.install(net)
        net.listing = [{"name": "Cyrillic.nocr", "type": "file", "size": len(DATABASE), "sha": blob_sha(DATABASE)}]
        self.install(net, seconv=False, database="Cyrillic")
        self.assertEqual(subtext.installed_databases(self.data), ["Latin.nocr", "Cyrillic.nocr"])
        self.assertTrue(subtext.installed_database(self.data).endswith("Cyrillic.nocr"))
        with self.assertRaisesRegex(subtext.InstallError, "not the name"):
            self.install(net, seconv=False, database="../evil")

    @unittest.skipUnless(POSIX, "shell script stand-in")
    def test_stop_ends_the_download_and_changes_nothing(self):
        net = Net(self.archive())
        original = net.__call__

        def stopping(url, stream=False, api=False):
            if url.startswith("https://example.test/"):
                self.cancelled.set()
            return original(url, stream, api)
        with self.assertRaises(subtext.Cancelled):
            self.install(stopping)
        self.assertFalse((self.data / "nocr" / "seconv").exists())
        self.assertEqual(list((self.data / "nocr").glob(".staging-*")), [])

    def test_a_worker_action_turns_failures_into_plain_messages_and_reports_progress(self):
        class Host:
            data_folder = self.data
            cancelled = self.cancelled
            memory = {}

            def report(host, text, fraction=None):
                self.report(text, fraction)
        with unittest_patch(subtext, "http_get", Net(b"", fail=lambda url: Response(b"", 500))):
            with self.assertRaisesRegex(RuntimeError, "error 500"):
                subtext.action("nocr-install", {"seconv": True, "database": "Latin"}, Host())
        with unittest_patch(subtext, "http_get", Net(b"")):
            listed = json.loads(subtext.action("nocr-databases", {}, Host()))
            self.assertEqual([entry["name"] for entry in listed], ["Latin", "Cyrillic"])

    @unittest.skipUnless(POSIX, "shell script stand-in")
    def test_checking_for_an_update_compares_versions(self):
        self.install(Net(self.archive()))
        newer = Net(self.archive(), latest=release(self.archive(), tag="5.7.0"))
        self.assertEqual(subtext.check_for_update(self.data, newer, "linux", "x86_64"), {"latest": "5.7.0", "installed": "5.6.0", "newer": True})
        same = Net(self.archive())
        self.assertFalse(subtext.check_for_update(self.data, same, "linux", "x86_64")["newer"])


def unittest_patch(module, name, value):
    from unittest.mock import patch
    return patch.object(module, name, value)


class UnpackTests(Case):
    def unpack(self, data, suffix):
        archive = self.root / ("a" + suffix)
        archive.write_bytes(data)
        subtext.unpack(archive, self.root / "out", self.cancelled)

    def test_members_that_leave_the_folder_are_refused(self):
        for name in ("../escape.txt", "/etc/escape.txt", "a/../../escape.txt", "C:/escape.txt", "..\\escape.txt"):
            with self.assertRaisesRegex(subtext.InstallError, "unsafe path"):
                self.unpack(tar_bytes({name: b"x"}), ".tar.gz")
            with self.assertRaisesRegex(subtext.InstallError, "unsafe path"):
                self.unpack(zip_bytes({name: b"x"}), ".zip")
        self.assertFalse((self.root / "escape.txt").exists())

    def test_links_out_of_the_folder_are_refused(self):
        for target in ("/etc/passwd", "../../outside"):
            with self.assertRaisesRegex(subtext.InstallError, "link"):
                self.unpack(tar_bytes({"ok": b"x"}, links=[("evil", target)]), ".tar.gz")

    def test_a_good_archive_unpacks_and_a_wrong_file_is_not_an_archive(self):
        self.unpack(tar_bytes({"SeConv/seconv": b"x", "SeConv/lib.so": b"y"}), ".tar.gz")
        self.assertTrue((self.root / "out" / "SeConv" / "seconv").is_file())
        self.assertEqual(subtext.find_seconv(self.root / "out").name, "seconv")
        (self.root / "text.zip").write_text("nothing")
        with self.assertRaisesRegex(subtext.InstallError, "not a .zip or .tar.gz"):
            subtext.unpack(self.root / "text.zip", self.root / "out2", self.cancelled)

    def test_an_archive_without_seconv_says_so(self):
        archive = self.root / "x.zip"
        archive.write_bytes(zip_bytes({"readme.txt": b"hi"}))
        with self.assertRaisesRegex(subtext.InstallError, "has no seconv"):
            subtext.stage_archive(archive, self.root / "stage", self.cancelled)


@unittest.skipUnless(POSIX, "shell script stand-in")
class FileTests(Case):
    def put(self, name, content):
        path = self.root / "Downloads" / name
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(content if isinstance(content, bytes) else content.encode())
        return path

    def install_files(self, *paths, **options):
        return subtext.install_files(self.data, [str(path) for path in paths], self.cancelled, self.report, "linux", "x86_64", **options)

    def test_a_tar_gz_a_zip_a_plain_program_and_a_database(self):
        for kind, path in (("tar", self.put("SeConv-Linux-x64.tar.gz", tar_bytes({"seconv": GOOD.encode(), "libse.xml": b"<x/>"}))),
                           ("zip", self.put("SeConv-Linux-x64.zip", zip_bytes({"SeConv/seconv": GOOD, "SeConv/libse.xml": "<x/>"})))):
            result = self.install_files(path, companions=False)
            self.assertEqual((result["seconv"], result["seconvVersion"], result["databases"]), (True, "5.6.0", []), kind)
            self.assertTrue(os.access(subtext.installed_seconv(self.data), os.X_OK), kind)
            self.assertTrue((self.data / "nocr" / "seconv" / "libse.xml").is_file(), kind)
        program = self.root / "unpacked" / "seconv"
        program.parent.mkdir()
        program.write_text(GOOD.replace("5.6.0", "5.8.0"))
        (program.parent / "libSkia.so").write_bytes(b"lib")
        (program.parent / "notes.txt").write_bytes(b"not copied")
        self.assertEqual(self.install_files(program)["seconvVersion"], "5.8.0")
        self.assertTrue((self.data / "nocr" / "seconv" / "libSkia.so").is_file())
        self.assertFalse((self.data / "nocr" / "seconv" / "notes.txt").exists())
        result = self.install_files(self.put("Latin.nocr", DATABASE))
        self.assertEqual(result["databases"], ["Latin.nocr"])
        self.assertEqual(subtext.installed_database(self.data), str(self.data / "nocr" / "Latin.nocr"))

    def test_a_database_beside_the_archive_comes_along(self):
        archive = self.put("SeConv-Linux-x64.tar.gz", tar_bytes({"seconv": GOOD.encode()}))
        self.put("Latin.nocr", DATABASE)
        result = self.install_files(archive)
        self.assertEqual((result["seconv"], result["databases"]), (True, ["Latin.nocr"]))

    def test_the_wrong_system_a_broken_program_and_unknown_files_are_explained(self):
        with self.assertRaisesRegex(subtext.InstallError, "another system.*SeConv-Linux-x64.tar.gz"):
            self.install_files(self.put("SeConv-Windows-x64.zip", zip_bytes({"seconv.exe": "x"})))
        with self.assertRaisesRegex(subtext.InstallError, "does not run"):
            self.install_files(self.put("SeConv-Linux-x64.tar.gz", tar_bytes({"seconv": BROKEN.encode()})))
        with self.assertRaisesRegex(subtext.InstallError, "can't tell what"):
            self.install_files(self.put("notes.txt", "hi"))
        with self.assertRaisesRegex(subtext.InstallError, "was not found"):
            self.install_files(self.root / "missing.nocr")
        with self.assertRaisesRegex(subtext.InstallError, "is empty"):
            self.install_files(self.put("Empty.nocr", b""))
        self.assertFalse((self.data / "nocr" / "seconv").exists())

    def test_downloads_detection_offers_this_systems_archive_and_nocr_files(self):
        self.put("SeConv-Linux-x64 (1).tar.gz", b"x")
        self.put("SeConv-Windows-x64.zip", b"x")
        self.put("Cyrillic.nocr", b"x")
        self.put("Latin.nocr", b"x")
        self.put("random.nocr.txt", b"x")
        found = subtext.downloads_found("linux", "x86_64", [self.root / "Downloads"])
        self.assertEqual(Path(found["seconv"]).name, "SeConv-Linux-x64 (1).tar.gz")
        self.assertEqual([Path(path).name for path in found["databases"]], ["Latin.nocr", "Cyrillic.nocr"])
        self.assertEqual(subtext.downloads_found("darwin", "arm64", [self.root / "Downloads"])["seconv"], "")
        self.assertEqual(subtext.downloads_found("linux", "x86_64", [self.root / "nowhere"]), {"seconv": "", "databases": []})

    def test_stop_while_unpacking(self):
        self.cancelled.set()
        with self.assertRaises(subtext.Cancelled):
            self.install_files(self.put("SeConv-Linux-x64.tar.gz", tar_bytes({"seconv": GOOD.encode()})), companions=False)
        self.assertFalse((self.data / "nocr" / "seconv").exists())


@unittest.skipUnless(POSIX, "shell script stand-in")
class DiscoveryTests(Case):
    def test_the_installed_copy_is_found_before_other_places(self):
        elsewhere = self.root / "bin"
        elsewhere.mkdir()
        (elsewhere / "seconv").write_text(GOOD)
        (elsewhere / "seconv").chmod(0o755)
        other_db = self.root / "config" / "Subtitle Edit" / "Ocr"
        other_db.mkdir(parents=True)
        (other_db / "Latin.nocr").write_bytes(b"other")
        from unittest.mock import patch
        with patch.object(subtext.shutil, "which", return_value=str(elsewhere / "seconv")):
            self.assertEqual(subtext.seconv_program("", self.data), str(elsewhere / "seconv"))
            self.install_files_quietly()
            self.assertEqual(subtext.seconv_program("", self.data), str(self.data / "nocr" / "seconv" / "seconv"))
            chosen = self.root / "mine"
            chosen.write_text("x")
            self.assertEqual(subtext.seconv_program(str(chosen), self.data), str(chosen))
        found = subtext.nocr_database("", "", "linux", {"XDG_CONFIG_HOME": str(self.root / "config")}, self.root, self.data)
        self.assertEqual(found, str(self.data / "nocr" / "Latin.nocr"))
        self.assertEqual(subtext.nocr_database("", "", "linux", {"XDG_CONFIG_HOME": str(self.root / "config")}, self.root, None),
                         str(other_db / "Latin.nocr"))

    def install_files_quietly(self):
        source = self.root / "src"
        source.mkdir()
        (source / "SeConv-Linux-x64.tar.gz").write_bytes(tar_bytes({"seconv": GOOD.encode()}))
        (source / "Latin.nocr").write_bytes(DATABASE)
        subtext.install_files(self.data, [str(source / "SeConv-Linux-x64.tar.gz")], self.cancelled, self.report, "linux", "x86_64")

    def test_tools_reports_the_installed_copy_and_what_to_download(self):
        class Host:
            data_folder = self.data
            memory = {}
        self.install_files_quietly()
        found = subtext.tools({}, {}, Host())
        self.assertEqual(found["seconv"], str(self.data / "nocr" / "seconv" / "seconv"))
        self.assertEqual((found["seconvVersion"], found["nocrDatabase"]), ("5.6.0", str(self.data / "nocr" / "Latin.nocr")))
        self.assertEqual(found["installed"]["databases"], ["Latin.nocr"])
        self.assertTrue(found["seconvAsset"].startswith("SeConv-"))


@unittest.skipUnless(os.environ.get("NOCR_NETWORK") == "1", "set NOCR_NETWORK=1 to download from GitHub")
class RealNetworkTests(unittest.TestCase):
    def test_the_real_one_click_install(self):
        with tempfile.TemporaryDirectory() as folder:
            data, reports = Path(folder), []
            result = subtext.install_online(data, True, "Latin", threading.Event(), lambda text, fraction=None: reports.append((text, fraction)))
            self.assertTrue(result["seconv"])
            self.assertGreaterEqual(subtext.version_numbers(result["seconvVersion"]), (5,))
            self.assertTrue(subtext.seconv_version(subtext.installed_seconv(data)))
            self.assertGreater((data / "nocr" / "Latin.nocr").stat().st_size, 100000)

            class Host:
                data_folder = data
                memory = {}
            found = subtext.tools({}, {}, Host())
            self.assertEqual(found["seconv"], subtext.installed_seconv(data))
            self.assertTrue(found["nocrDatabase"].endswith("Latin.nocr"))
            self.assertEqual(reports[-1][1], 1)
            print("\nReal install:", result, "\nreports:", len(reports))


if __name__ == "__main__":
    unittest.main()
