#!/usr/bin/env python3
"""Tests of tools/package.py: archive extraction and its refusals, the NVIDIA tree, and a
whole run from a folder of archives.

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


class MergeCuda(Scratch):
    def cuda(self, name, entries):
        """An extracted cuda archive."""
        archive = self.root / f"{name}.tar.gz"
        write_tar(archive, entries)
        package.extract(archive, self.root / name)

        return self.root / name

    def test_nvidia_files_are_shared_and_the_rest_stays_with_the_component(self):
        out = self.root / "cuda"
        owners = {}
        first = self.cuda(
            "first",
            [
                ("libcudnn.so.9", "cudnn"),
                ("libnvrtc.so.12", "nvrtc"),
                ("libonnxruntime_providers_cuda.so", "provider one"),
                ("nvidia-licenses/cudnn.txt", "license"),
            ],
        )
        second = self.cuda(
            "second",
            [
                ("libcudnn.so.9", "cudnn"),
                ("libcufft.so.11", "cufft"),
                ("libonnxruntime_providers_cuda.so", "provider two"),
                ("licenses/nvidia/cudnn.txt", "license"),
                ("licenses/onnxruntime/LICENSE", "ort"),
            ],
        )

        package.merge_cuda(first, Path("One"), out, owners, "One")
        package.merge_cuda(second, Path("Two"), out, owners, "Two")

        self.assertEqual(
            sorted(path.relative_to(out).as_posix() for path in out.rglob("*") if path.is_file()),
            [
                "One/libonnxruntime_providers_cuda.so",
                "Two/libonnxruntime_providers_cuda.so",
                "Two/licenses/onnxruntime/LICENSE",
                "nvidia/libcudnn.so.9",
                "nvidia/libcufft.so.11",
                "nvidia/libnvrtc.so.12",
                "nvidia/licenses/cudnn.txt",
            ],
        )
        self.assertEqual((out / "One" / "libonnxruntime_providers_cuda.so").read_text(), "provider one")
        self.assertEqual((out / "Two" / "libonnxruntime_providers_cuda.so").read_text(), "provider two")

    def test_library_that_differs_between_components_is_refused(self):
        out = self.root / "cuda"
        owners = {}
        first = self.cuda("first", [("libcudnn.so.9", "cudnn 9.5")])
        second = self.cuda("second", [("libcudnn.so.9", "cudnn 9.6")])

        package.merge_cuda(first, Path("One"), out, owners, "One")

        with self.assertRaisesRegex(package.Refused, "differs between One and Two"):
            package.merge_cuda(second, Path("Two"), out, owners, "Two")

    @unittest.skipUnless(LINKS, "no symbolic links here")
    def test_link_and_file_of_one_name_compare_by_what_they_hold(self):
        out = self.root / "cuda"
        owners = {}
        first = self.cuda(
            "first", [("libcudnn.so.9.5.1", "cudnn"), ("libcudnn.so.9", None, "libcudnn.so.9.5.1")]
        )
        second = self.cuda("second", [("libcudnn.so.9", "cudnn")])

        package.merge_cuda(first, Path("One"), out, owners, "One")
        package.merge_cuda(second, Path("Two"), out, owners, "Two")

        self.assertTrue((out / "nvidia" / "libcudnn.so.9").is_symlink())
        self.assertEqual((out / "nvidia" / "libcudnn.so.9").read_text(), "cudnn")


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
        write_tar(
            archives / "App_1.2_Linux64_cuda.tar.gz",
            [("libcudnn.so.9", "cudnn"), ("libonnxruntime_providers_cuda.so", "provider")],
        )

        code = self.run_package(
            [
                {
                    "name": "App",
                    "repo": "nobody/app",
                    "assets": {"win64": "App_*_Win64.zip", "linux64": "App_*_Linux64.tar.gz"},
                    "cuda": {"linux64": "App_*_Linux64_cuda.tar.gz"},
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
        cuda = self.root / "package-cuda"

        self.assertTrue((tree / "App" / "App").is_file())
        self.assertTrue((tree / "MikanLauncher").is_file())
        self.assertTrue((tree / "catalog.json").is_file())
        self.assertFalse((tree / "plugins").exists(), "a component with no Linux archive is left out")
        self.assertEqual(
            json.loads((tree / "package.json").read_text()), {"components": {"App": "1.2"}}
        )
        self.assertTrue((cuda / "nvidia" / "libcudnn.so.9").is_file())
        self.assertTrue((cuda / "App" / "libonnxruntime_providers_cuda.so").is_file())
        self.assertFalse((tree / "App" / "libcudnn.so.9").exists())

    def test_missing_required_archive_fails_and_an_optional_one_is_skipped(self):
        (self.root / "archives").mkdir()

        required = {"name": "App", "repo": "nobody/app", "assets": {"linux64": "App_*_Linux64.tar.gz"}, "dest": "App"}

        self.assertEqual(self.run_package([required], "linux64"), 1)
        self.assertEqual(self.run_package([{**required, "optional": True}], "linux64"), 0)

    def test_no_cuda_leaves_the_nvidia_tree_as_it_stands(self):
        archives = self.root / "archives"
        archives.mkdir()
        write_tar(archives / "App_1.2_Linux64.tar.gz", [("App", "binary", 0o755)])

        app = {
            "name": "App",
            "repo": "nobody/app",
            "assets": {"linux64": "App_*_Linux64.tar.gz"},
            "cuda": {"linux64": "App_*_Linux64_cuda.tar.gz"},
            "dest": "App",
        }
        cuda = self.root / "package-cuda"
        cuda.mkdir()
        (cuda / "kept.txt").write_text("another run's tree")

        self.assertEqual(self.run_package([app], "linux64", extra=["--no-cuda"]), 0)
        self.assertTrue((self.root / "package" / "App" / "App").is_file())
        self.assertEqual((cuda / "kept.txt").read_text(), "another run's tree")

    def test_missing_cuda_archive_of_a_packaged_component_fails(self):
        archives = self.root / "archives"
        archives.mkdir()
        write_tar(archives / "App_1.2_Linux64.tar.gz", [("App", "binary", 0o755)])

        code = self.run_package(
            [
                {
                    "name": "App",
                    "repo": "nobody/app",
                    "assets": {"linux64": "App_*_Linux64.tar.gz"},
                    "cuda": {"linux64": "App_*_Linux64_cuda.tar.gz"},
                    "dest": "App",
                    "optional": True,
                }
            ],
            "linux64",
        )

        self.assertEqual(code, 1)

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
