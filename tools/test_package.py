#!/usr/bin/env python3
"""Tests of tools/package.py: archive extraction and its refusals, the NVIDIA list and its
fetch, and a whole run from a folder of archives.

    python tools/test_package.py
"""

import io
import json
import os
import sys
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import package  # noqa: E402

# Symbolic links need a privilege on Windows that a test run may not hold
LINKS = os.name != "nt"

# The fetch is a shell script, which the package script runs on Linux alone
SHELL = os.name != "nt"

# A stand-in for an app's fetch script: it writes its list's lines, in place of fetching
# them, into the folder it is given, and a license text into the other
FETCH_SCRIPT = """#!/usr/bin/env bash
set -euo pipefail
mkdir -p "$2" "$3"
cp "$1" "$2/fetched.txt"
echo "${GH_TOKEN:-no token}" > "$2/token.txt"
echo license > "$3/license.txt"
"""

FAILING_FETCH_SCRIPT = """#!/usr/bin/env bash
echo "the archive does not match its sha256" >&2
exit 1
"""


def nvidia_app(name, manifest, script=FETCH_SCRIPT):
    """The entries of an app archive that ships the fetch."""
    return [
        (name, "binary", 0o755),
        ("nvidia-runtime.txt", manifest),
        ("fetch-nvidia.sh", script, 0o755),
    ]


def write_tar(path, entries):
    """Writes a gzipped tarball. Each entry is (name, content) for a file, with an
    optional third item for its mode, or (name, None, target) for a symbolic link."""
    with tarfile.open(path, "w:gz") as archive:
        for entry in entries:
            name, content = entry[0], entry[1]
            info = tarfile.TarInfo(name)

            if content is None:
                info.type = tarfile.SYMTYPE
                info.linkname = entry[2]
                archive.addfile(info)
            else:
                data = content.encode()
                info.size = len(data)
                info.mode = entry[2] if len(entry) > 2 else 0o644
                archive.addfile(info, io.BytesIO(data))


class Scratch(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)


class ExtractTar(Scratch):
    def test_files_land_under_the_destination(self):
        archive = self.root / "app.tar.gz"
        write_tar(archive, [("./App", "binary", 0o755), ("./resources/text.txt", "text")])

        package.extract(archive, self.root / "out")

        self.assertEqual((self.root / "out" / "App").read_text(), "binary")
        self.assertEqual((self.root / "out" / "resources" / "text.txt").read_text(), "text")

    @unittest.skipUnless(LINKS, "no symbolic links here")
    def test_executable_bit_and_inside_link_are_kept(self):
        archive = self.root / "app.tar.gz"
        write_tar(
            archive,
            [("App", "binary", 0o755), ("libx.so.1.2", "library"), ("libx.so.1", None, "libx.so.1.2")],
        )

        package.extract(archive, self.root / "out")

        self.assertTrue(os.access(self.root / "out" / "App", os.X_OK))
        self.assertFalse(os.access(self.root / "out" / "libx.so.1.2", os.X_OK))
        self.assertTrue((self.root / "out" / "libx.so.1").is_symlink())
        self.assertEqual((self.root / "out" / "libx.so.1").read_text(), "library")

    def test_entry_outside_the_folder_is_refused(self):
        archive = self.root / "app.tar.gz"
        write_tar(archive, [("ok.txt", "fine"), ("../escaped.txt", "out")])

        with self.assertRaises(package.Refused):
            package.extract(archive, self.root / "out")

        self.assertFalse((self.root / "escaped.txt").exists())
        self.assertFalse((self.root / "out" / "ok.txt").exists(), "nothing is written from a refused archive")

    def test_link_out_of_the_folder_is_refused(self):
        for target in ("../outside", "/etc/passwd", "sub/../../outside"):
            with self.subTest(target=target):
                archive = self.root / "app.tar.gz"
                write_tar(archive, [("link", None, target)])

                with self.assertRaises(package.Refused):
                    package.extract(archive, self.root / "out")

    def test_hard_link_is_refused(self):
        archive = self.root / "app.tar.gz"

        with tarfile.open(archive, "w:gz") as bundle:
            info = tarfile.TarInfo("hard")
            info.type = tarfile.LNKTYPE
            info.linkname = "elsewhere"
            bundle.addfile(info)

        with self.assertRaises(package.Refused):
            package.extract(archive, self.root / "out")

    def test_unreadable_archive_is_refused(self):
        archive = self.root / "app.tar.gz"
        archive.write_text("not a tarball")

        with self.assertRaises(package.Refused):
            package.extract(archive, self.root / "out")


class ExtractZip(Scratch):
    def test_entry_outside_the_folder_is_refused(self):
        archive = self.root / "app.zip"

        with zipfile.ZipFile(archive, "w") as bundle:
            bundle.writestr("../escaped.txt", "out")

        with self.assertRaises(package.Refused):
            package.extract(archive, self.root / "out")


class WholeRun(Scratch):
    def run_package(self, components, platform, store=None, extra=()):
        (self.root / "components.json").write_text(json.dumps({"components": components}))
        launcher = self.root / "MikanLauncher"
        launcher.write_text("launcher")

        return package.main(
            [
                "--launcher", str(launcher),
                "--out", str(self.root / "package"),
                "--platform", platform,
                "--components", str(self.root / "components.json"),
                "--from-dir", str(self.root / "archives"),
                *(["--store", store] if store else []),
                *extra,
            ]
        )

    def test_linux_package_from_a_folder_of_archives(self):
        archives = self.root / "archives"
        archives.mkdir()
        write_tar(archives / "App_1.2_Linux64.tar.gz", [("App", "binary", 0o755)])

        code = self.run_package(
            [
                {
                    "name": "App",
                    "repo": "nobody/app",
                    "assets": {"win64": "App_*_Win64.zip", "linux64": "App_*_Linux64.tar.gz"},
                    "dest": "App",
                },
                {
                    "name": "Plugin",
                    "repo": "nobody/plugin",
                    "assets": {"win64": "Plugin_*.zip"},
                    "dest": "plugins/host",
                },
            ],
            "linux64",
        )

        self.assertEqual(code, 0)

        tree = self.root / "package"

        self.assertTrue((tree / "App" / "App").is_file())
        self.assertTrue((tree / "MikanLauncher").is_file())
        self.assertTrue((tree / "catalog.json").is_file())
        self.assertFalse((tree / "plugins").exists(), "a component with no Linux archive is left out")
        self.assertEqual(
            json.loads((tree / "package.json").read_text()), {"components": {"App": "1.2"}}
        )
        self.assertFalse((tree / "nvidia-runtime.txt").exists(), "no app ships a list")
        self.assertFalse((self.root / "package-cuda").exists())

    def test_missing_required_archive_fails_and_an_optional_one_is_skipped(self):
        (self.root / "archives").mkdir()

        required = {"name": "App", "repo": "nobody/app", "assets": {"linux64": "App_*_Linux64.tar.gz"}, "dest": "App"}

        self.assertEqual(self.run_package([required], "linux64"), 1)
        self.assertEqual(self.run_package([{**required, "optional": True}], "linux64"), 0)

    def nvidia_components(self):
        return [
            {"name": name, "repo": f"nobody/{name.lower()}", "assets": {"linux64": f"{name}_*_Linux64.tar.gz"}, "dest": name}
            for name in ("One", "Two")
        ]

    def nvidia_archives(self, first, second, script=FETCH_SCRIPT):
        archives = self.root / "archives"
        archives.mkdir()
        write_tar(archives / "One_1.0_Linux64.tar.gz", nvidia_app("One", first, script))
        write_tar(archives / "Two_2.0_Linux64.tar.gz", nvidia_app("Two", second, script))

    @unittest.skipUnless(SHELL, "the fetch is a shell script")
    def test_one_list_is_fetched_once_into_the_shared_folder(self):
        self.nvidia_archives("the list", "the list")
        os.environ["GH_TOKEN"] = "a secret"
        self.addCleanup(os.environ.pop, "GH_TOKEN")

        self.assertEqual(self.run_package(self.nvidia_components(), "linux64"), 0)

        tree = self.root / "package"
        cuda = self.root / "package-cuda"

        self.assertEqual((tree / "nvidia-runtime.txt").read_text(), "the list")
        self.assertTrue(os.access(tree / "fetch-nvidia.sh", os.X_OK))
        self.assertEqual((cuda / "nvidia" / "fetched.txt").read_text(), "the list")
        self.assertEqual((cuda / "nvidia" / "nvidia-runtime.txt").read_text(), "the list")
        self.assertEqual((cuda / "nvidia" / "licenses" / "license.txt").read_text(), "license\n")
        self.assertEqual(
            (cuda / "nvidia" / "token.txt").read_text(), "no token\n", "the script sees no token of this run"
        )
        self.assertEqual(sorted(path.name for path in cuda.iterdir()), ["nvidia"])
        self.assertFalse((tree / "nvidia").exists())

    def test_apps_that_ship_different_lists_are_refused(self):
        self.nvidia_archives("one list", "another list")

        self.assertEqual(self.run_package(self.nvidia_components(), "linux64", extra=["--no-cuda"]), 1)

    def test_app_that_ships_the_list_without_the_script_is_refused(self):
        archives = self.root / "archives"
        archives.mkdir()
        write_tar(
            archives / "One_1.0_Linux64.tar.gz", [("One", "binary", 0o755), ("nvidia-runtime.txt", "the list")]
        )

        self.assertEqual(self.run_package([self.nvidia_components()[0]], "linux64", extra=["--no-cuda"]), 1)

    @unittest.skipUnless(SHELL, "the fetch is a shell script")
    def test_failed_fetch_fails_the_run(self):
        self.nvidia_archives("the list", "the list", FAILING_FETCH_SCRIPT)

        self.assertEqual(self.run_package(self.nvidia_components(), "linux64"), 1)

    def test_no_cuda_leaves_the_nvidia_tree_as_it_stands(self):
        self.nvidia_archives("the list", "the list")
        cuda = self.root / "package-cuda"
        cuda.mkdir()
        (cuda / "kept.txt").write_text("another run's tree")

        self.assertEqual(self.run_package(self.nvidia_components(), "linux64", extra=["--no-cuda"]), 0)
        self.assertEqual((self.root / "package" / "nvidia-runtime.txt").read_text(), "the list")
        self.assertEqual((cuda / "kept.txt").read_text(), "another run's tree")
        self.assertFalse((cuda / "nvidia").exists())

    def store_components(self):
        """A component that ships its own archive to itch, and one that ships the same
        archive to every store."""
        return [
            {
                "name": "App",
                "repo": "nobody/app",
                "assets": {"win64": "App_*_Win64.zip", "linux64": "App_*_Linux64.tar.gz"},
                "stores": {"itch": {"linux64": "App_*_Linux64_Itch.tar.gz"}},
                "dest": "App",
            },
            {
                "name": "Tool",
                "repo": "nobody/tool",
                "assets": {"linux64": "Tool_*_Linux64.tar.gz"},
                "dest": "Tool",
            },
        ]

    def test_store_picks_its_own_archive_and_the_default_takes_the_other(self):
        archives = self.root / "archives"
        archives.mkdir()
        write_tar(archives / "App_1.2_Linux64.tar.gz", [("App", "steam build", 0o755)])
        write_tar(archives / "App_1.2_Linux64_Itch.tar.gz", [("App", "itch build", 0o755)])
        write_tar(archives / "Tool_3.0_Linux64.tar.gz", [("Tool", "tool", 0o755)])

        self.assertEqual(self.run_package(self.store_components(), "linux64", "itch"), 0)
        self.assertEqual((self.root / "package" / "App" / "App").read_text(), "itch build")
        self.assertEqual((self.root / "package" / "Tool" / "Tool").read_text(), "tool")

        self.assertEqual(self.run_package(self.store_components(), "linux64"), 0)
        self.assertEqual((self.root / "package" / "App" / "App").read_text(), "steam build")
        self.assertEqual((self.root / "package" / "Tool" / "Tool").read_text(), "tool")

    def test_store_entry_stands_in_for_the_assets_on_every_platform(self):
        archives = self.root / "archives"
        archives.mkdir()

        with zipfile.ZipFile(archives / "App_1.2_Win64.zip", "w") as bundle:
            bundle.writestr("App.exe", "steam build")

        components = [self.store_components()[0]]

        self.assertEqual(self.run_package(components, "win64", "itch"), 0)
        self.assertFalse((self.root / "package" / "App").exists(), "the itch entry names no Windows archive")

        self.assertEqual(self.run_package(components, "win64", "steam"), 0)
        self.assertEqual((self.root / "package" / "App" / "App.exe").read_text(), "steam build")

    def test_steamworks_library_is_refused_outside_steam(self):
        archives = self.root / "archives"
        archives.mkdir()
        write_tar(
            archives / "Tool_3.0_Linux64.tar.gz",
            [("Tool", "tool", 0o755), ("./libsteam_api.so", "steamworks")],
        )

        with zipfile.ZipFile(archives / "Tool_3.0_Win64.zip", "w") as bundle:
            bundle.writestr("Tool.exe", "tool")
            bundle.writestr("bin/steam_api64.dll", "steamworks")

        tool = {
            "name": "Tool",
            "repo": "nobody/tool",
            "assets": {"win64": "Tool_*_Win64.zip", "linux64": "Tool_*_Linux64.tar.gz"},
            "dest": "Tool",
            "optional": True,
        }

        for platform in ("linux64", "win64"):
            with self.subTest(platform=platform):
                self.assertEqual(self.run_package([tool], platform, "itch"), 1)
                self.assertFalse((self.root / "package" / "Tool").exists(), "nothing is written from it")
                self.assertEqual(self.run_package([tool], platform, "steam"), 0)


if __name__ == "__main__":
    unittest.main()
