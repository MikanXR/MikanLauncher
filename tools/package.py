#!/usr/bin/env python3
"""Assemble the package tree the launcher ships in.

Reads components.json, fetches each component's pinned release archive for the
platform with the gh CLI, extracts it to its place in the tree, copies in the
launcher and its catalog, and writes package.json naming each component's version.

Usage: python tools/package.py --launcher <MikanLauncher binary> [--out <dir>]
                               [--platform win64|linux64] [--cuda-out <dir>]
                               [--components <file>] [--from-dir <dir>]
                               [--store steam|itch] [--no-cuda]
  --launcher <file>    the built launcher to ship
  --out <dir>          the tree to write, package/ by default; replaced if present
  --platform <name>    the platform the tree is for, the one this runs on by default
  --cuda-out <dir>     the NVIDIA tree to write, <out>-cuda by default; replaced if
                       present, and written only when a component has a cuda archive
  --components <file>  the pins, components.json by default
  --from-dir <dir>     a folder searched for each asset before GitHub, so an archive
                       built on this machine can stand in for a release
  --store <name>       the store the tree is for, steam by default
  --no-cuda            leave the NVIDIA tree alone: no cuda archive is fetched and
                       nothing at --cuda-out is touched, for a second tree whose
                       NVIDIA tree another run already wrote

A component names its archive per platform under "assets". One with no archive for
the platform is not part of that platform's package, and is reported as such.

A component that ships a different archive to a store names it under "stores", by
store and then by platform, and that entry stands in for "assets" in that store's
package. Every other component ships the same archive to every store. A package
for a store other than Steam holds no Steamworks library: an archive that carries
one is refused, since it was built for Steam.

A component may also name a cuda archive per platform under "cuda": the libraries
its models need to run on an NVIDIA card, which unpack over the component's own
folder when it is installed alone. In the package they go to a second tree, which
ships as an optional download and unpacks over the first. There the NVIDIA
libraries of every component share one nvidia/ folder beside the component
folders, where each app looks after its own folder, and the rest of each cuda
archive keeps its place under the component's folder. Two components that carry
the same NVIDIA library must carry the same bytes.

A component in a private repository names, as "token_env", the environment
variable holding a token that can read its releases. Its download runs under that
token when the variable is set, and under the caller's own gh sign-in when it is
not, so a run on a developer's machine needs no extra setup.

A component whose pin has no tag, or whose archive cannot be fetched, is a gap. A
gap in an optional component is reported and skipped. A gap in a required one
fails the run, and so does any archive that is unreadable or holds an entry
outside its folder. Exits 0 when the whole tree was written and 1 otherwise.
"""

import argparse
import fnmatch
import hashlib
import json
import os
import posixpath
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent

PLATFORMS = ["win64", "linux64"]

# The stores a package is assembled for, the default first
STORES = ["steam", "itch"]

# The Steamworks runtime library by its name on each platform
STEAMWORKS_LIBRARIES = ["steam_api64.dll", "libsteam_api.so"]

# How many times a release download is tried, and the pause between two tries
DOWNLOAD_ATTEMPTS = 3
DOWNLOAD_PAUSE_SECONDS = 5

# The folder of the cuda tree the components' NVIDIA libraries share
NVIDIA_DIR = "nvidia"

# What of a cuda archive is NVIDIA's: the libraries, at the archive's root, and the
# folders their license texts sit in
NVIDIA_LIBRARY_PATTERNS = ["libcu*.so*", "libnv*.so*"]
NVIDIA_LICENSE_DIRS = ["nvidia-licenses", "licenses/nvidia"]


class Refused(Exception):
    """An archive that cannot be trusted or read."""


def host_platform():
    return "win64" if os.name == "nt" else "linux64"


def find_asset(component, pattern, from_dir, scratch):
    """The archive matching the pattern and its version, or None with the reason it is
    absent."""
    if from_dir is not None:
        matches = sorted(p for p in from_dir.iterdir() if fnmatch.fnmatch(p.name, pattern))

        if matches:
            # A local archive is not the pinned release, so its own name gives the version
            return matches[-1], version_of(matches[-1].name, pattern, None), None

    tag = component.get("tag")

    if not tag:
        return None, None, "no release is pinned"

    # A large archive's download can be cut off part way, so a failed one is tried again
    # into a folder of its own.
    for attempt in range(DOWNLOAD_ATTEMPTS):
        if attempt:
            time.sleep(DOWNLOAD_PAUSE_SECONDS)

        target = Path(tempfile.mkdtemp(dir=scratch))

        fetched = subprocess.run(
            ["gh", "release", "download", tag, "-R", component["repo"], "-p", pattern, "-D", str(target)],
            capture_output=True,
            text=True,
            check=False,
            env=download_environment(component),
        )

        if fetched.returncode == 0:
            break

    if fetched.returncode != 0:
        return None, None, fetched.stderr.strip() or "the download failed"

    matches = sorted(target.iterdir())

    if not matches:
        return None, None, f"release {tag} has no asset matching {pattern}"

    return matches[-1], version_of(matches[-1].name, pattern, tag), None


def asset_pattern(component, platform, store):
    """The name pattern of the component's archive for the platform in the store's
    package, or None when it has none: the store's own entry where the component names
    one, and its assets otherwise."""
    assets = component.get("stores", {}).get(store) or component.get("assets", {})

    return assets.get(platform)


def archive_names(archive):
    """The names of an archive's entries."""
    try:
        if archive.name.endswith((".tar.gz", ".tgz")):
            with tarfile.open(archive, "r:gz") as bundle:
                return bundle.getnames()

        with zipfile.ZipFile(archive) as bundle:
            return bundle.namelist()
    except (zipfile.BadZipFile, tarfile.TarError, OSError) as problem:
        raise Refused(f"{archive.name} cannot be read: {problem}") from problem


def refuse_steamworks(archive):
    """Refuses an archive that carries a Steamworks library."""
    for name in archive_names(archive):
        if posixpath.basename(name) in STEAMWORKS_LIBRARIES:
            raise Refused(f"{archive.name} holds {name}, so it was built for Steam")


def download_environment(component):
    """The environment gh downloads the component under: the caller's, with the
    component's own token as GH_TOKEN when its "token_env" variable is set."""
    environment = dict(os.environ)
    token = os.environ.get(component.get("token_env") or "", "")

    if token:
        environment["GH_TOKEN"] = token

    return environment


def version_of(name, pattern, tag):
    """The version a tag names, or the part of the asset's name its wildcard matched."""
    if tag:
        return tag.removeprefix("v")

    head, _, tail = pattern.partition("*")

    return name[len(head) : len(name) - len(tail)] or "unknown"


def extract(archive, dest):
    """Extracts a zip or a gzipped tarball, told apart by name, refusing any entry that
    would land outside its destination."""
    try:
        if archive.name.endswith((".tar.gz", ".tgz")):
            extract_tar(archive, dest)
        else:
            extract_zip(archive, dest)
    except (zipfile.BadZipFile, tarfile.TarError, OSError) as problem:
        raise Refused(f"{archive.name} cannot be read: {problem}") from problem


def extract_zip(archive, dest):
    dest.mkdir(parents=True, exist_ok=True)
    root = dest.resolve()

    with zipfile.ZipFile(archive) as bundle:
        for entry in bundle.infolist():
            target = (root / entry.filename).resolve()

            if root != target and root not in target.parents:
                raise Refused(f"{archive.name} holds an entry outside its folder: {entry.filename}")

        bundle.extractall(root)


def inside(path):
    """Whether an archive path, already normalized, stays in the folder it is relative to."""
    return not (path.startswith("/") or path == ".." or path.startswith("../"))


def extract_tar(archive, dest):
    """Extracts a tarball's folders, files, and links. A file keeps whether it is
    executable and nothing else of its mode or ownership. A symbolic link is kept when it
    points inside the folder, since a library's shorter names are links to it. Anything
    else, a hard link or a device for one, is refused."""
    dest.mkdir(parents=True, exist_ok=True)

    with tarfile.open(archive, "r:gz") as bundle:
        members = bundle.getmembers()

        for member in members:
            name = posixpath.normpath(member.name)

            if not inside(name):
                raise Refused(f"{archive.name} holds an entry outside its folder: {member.name}")

            if member.issym():
                target = posixpath.normpath(posixpath.join(posixpath.dirname(name), member.linkname))

                if member.linkname.startswith("/") or not inside(target):
                    raise Refused(f"{archive.name} holds a link out of its folder: {member.name}")
            elif not (member.isdir() or member.isfile()):
                raise Refused(f"{archive.name} holds an entry that is not a file: {member.name}")

        for member in members:
            name = posixpath.normpath(member.name)

            if name == ".":
                continue

            target = dest / name

            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)

                continue

            target.parent.mkdir(parents=True, exist_ok=True)

            if target.is_symlink() or target.exists():
                target.unlink()

            if member.issym():
                os.symlink(member.linkname, target)

                continue

            with bundle.extractfile(member) as source, open(target, "wb") as file:
                shutil.copyfileobj(source, file)

            target.chmod(0o755 if member.mode & 0o111 else 0o644)


def is_nvidia_library(relative):
    return len(relative.parts) == 1 and any(
        fnmatch.fnmatch(relative.name, pattern) for pattern in NVIDIA_LIBRARY_PATTERNS
    )


def nvidia_license_path(relative):
    """Where an NVIDIA license text goes under the shared folder, or None for any other
    file."""
    path = relative.as_posix()

    for folder in NVIDIA_LICENSE_DIRS:
        if path.startswith(folder + "/"):
            return Path("licenses") / path[len(folder) + 1 :]

    return None


def digest(path):
    """The hash of a file's bytes, read through a link to the file it names."""
    hasher = hashlib.sha256()

    with open(path, "rb") as file:
        for block in iter(lambda: file.read(1 << 20), b""):
            hasher.update(block)

    return hasher.hexdigest()


def place(source, target):
    """Moves a file or a link to its place in the tree."""
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(source, target)


def merge_cuda(extracted, component_dest, cuda_out, owners, component_name):
    """Moves one component's extracted cuda archive into the cuda tree: its NVIDIA
    libraries and their license texts to the shared folder, the rest under the
    component's own folder. owners remembers which component supplied each shared file,
    and a later component's copy of one must hold the same bytes."""
    entries = sorted(path for path in extracted.rglob("*") if path.is_symlink() or path.is_file())

    # The hashes are read before anything moves, since a link is read through its target
    shared = {}

    for path in entries:
        relative = path.relative_to(extracted)

        if is_nvidia_library(relative):
            shared[path] = (Path(relative.name), digest(path))
        elif (license_path := nvidia_license_path(relative)) is not None:
            shared[path] = (license_path, digest(path))

    for path in entries:
        relative = path.relative_to(extracted)

        if path not in shared:
            place(path, cuda_out / component_dest / relative)

            continue

        shared_path, content = shared[path]
        owner = owners.get(shared_path)

        if owner is None:
            owners[shared_path] = (component_name, content)
            place(path, cuda_out / NVIDIA_DIR / shared_path)
        elif owner[1] != content:
            raise Refused(
                f"{shared_path.as_posix()} differs between {owner[0]} and {component_name}: "
                "the components must be built against the same NVIDIA libraries"
            )


def main(argv=None):
    parser = argparse.ArgumentParser(description="Assemble the launcher's package tree.")
    parser.add_argument("--launcher", type=Path, required=True)
    parser.add_argument("--out", type=Path, default=REPO / "package")
    parser.add_argument("--platform", choices=PLATFORMS, default=host_platform())
    parser.add_argument("--cuda-out", type=Path)
    parser.add_argument("--components", type=Path, default=REPO / "components.json")
    parser.add_argument("--from-dir", type=Path)
    parser.add_argument("--store", choices=STORES, default=STORES[0])
    parser.add_argument("--no-cuda", action="store_true")
    arguments = parser.parse_args(argv)

    if not arguments.launcher.is_file():
        print(f"error: no launcher at {arguments.launcher}", file=sys.stderr)
        return 1

    components = json.loads(arguments.components.read_text(encoding="utf-8"))["components"]
    platform = arguments.platform
    store = arguments.store
    out = arguments.out
    cuda_out = arguments.cuda_out or out.with_name(out.name + "-cuda")

    for tree in (out,) if arguments.no_cuda else (out, cuda_out):
        if tree.exists():
            shutil.rmtree(tree)

    out.mkdir(parents=True)

    versions = {}
    lines = []
    owners = {}
    failed = False

    with tempfile.TemporaryDirectory() as scratch:
        scratch = Path(scratch)

        for component in components:
            name = component["name"]
            pattern = asset_pattern(component, platform, store)

            if pattern is None:
                lines.append(f"- {name}: not part of the {platform} package")

                continue

            archive, version, reason = find_asset(component, pattern, arguments.from_dir, scratch)

            if archive is None:
                if component.get("optional", False):
                    lines.append(f"- {name}: skipped, {reason}")
                else:
                    lines.append(f"- {name}: MISSING, {reason}")
                    failed = True

                continue

            # An archive that cannot be trusted or read fails the run, optional or not.
            try:
                if store != STORES[0]:
                    refuse_steamworks(archive)

                extract(archive, out / component["dest"])
            except Refused as problem:
                lines.append(f"- {name}: REFUSED, {problem}")
                failed = True

                continue

            versions[name] = version
            lines.append(f"- {name}: {version} from {archive.name}")

            cuda_pattern = component.get("cuda", {}).get(platform)

            if cuda_pattern is None or arguments.no_cuda:
                continue

            # The component is in the package, so its cuda archive is not optional: a
            # package whose NVIDIA tree lacks one app's libraries runs that app on the CPU.
            cuda_archive, _, reason = find_asset(component, cuda_pattern, arguments.from_dir, scratch)

            if cuda_archive is None:
                lines.append(f"- {name} cuda: MISSING, {reason}")
                failed = True

                continue

            try:
                extracted = Path(tempfile.mkdtemp(dir=scratch))
                extract(cuda_archive, extracted)
                merge_cuda(extracted, Path(component["dest"]), cuda_out, owners, name)
            except Refused as problem:
                lines.append(f"- {name} cuda: REFUSED, {problem}")
                failed = True

                continue

            lines.append(f"- {name} cuda: from {cuda_archive.name}")

    shutil.copy2(arguments.launcher, out / arguments.launcher.name)
    shutil.copy2(REPO / "catalog.json", out / "catalog.json")
    (out / "package.json").write_text(
        json.dumps({"components": versions}, indent=4) + "\n", encoding="utf-8"
    )

    summary = "\n".join([f"Package components for {platform}, the {store} store:", *lines])

    if cuda_out.exists() and not arguments.no_cuda:
        shared = sum(1 for path in (cuda_out / NVIDIA_DIR).rglob("*") if not path.is_dir())
        summary += f"\nNVIDIA tree: {cuda_out.name}, {shared} shared files in {NVIDIA_DIR}/"

    print(summary)

    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as report:
            report.write(summary + "\n")

    if failed:
        print("error: a component is missing or was refused", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
