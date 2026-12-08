# MikanLauncher

The top level launcher for the MikanXR package. It starts the MikanXR editor, a tracking app, and a character renderer from one window, lets you choose which app fills the tracking and renderer slots, and keeps the MikanXR plugin current inside VNyan or Warudo.

It is a small native program: Rust with a [Slint](https://slint.dev) window drawn by the software renderer, so it holds no GPU context beside the apps it starts. Windows is the first platform. The code that differs per platform sits behind one module so macOS and Linux can follow.

## Using it

Each row is a slot:

- **MikanXR**: the editor
- **Tracking App**: MikanTrack, XR Animator, Virtual Motion Capture, Webcam Motion Capture, or any program you pick under Custom
- **Character Renderer**: MikanStudio, VNyan, Warudo, or any program you pick under Custom
- **Remote Sender**: MikanTap, which sends a picture from this PC to a MikanXR editor on another. Windows only, so the row is absent elsewhere

Pick "None" to leave a slot out. Apps shipped in the package are found on their own, and Warudo is found through your Steam library. For anything else, press Browse once and the launcher remembers where it is.

Launch starts a slot's app and Launch All starts every slot that is ready. A running app's button becomes Stop, which asks the app to close the way closing its window would. If it has not closed after five seconds the button becomes Force stop, which ends it without saving. The launcher never starts a second copy of an app that is already running, whoever started the first.

When VNyan or Warudo is selected the launcher compares the MikanXR plugin inside that app with the one in the package and offers Install or Update when they differ. It compares file contents, so it reports "differs" without claiming which copy is newer. VNyan also needs "Allow 3rd party Mods/Plugins" turned on in its Misc settings, and the launcher says so when it is off.

Your choices are kept in `%APPDATA%\MikanXR\Launcher\settings.json`.

## Package layout

The launcher expects this tree around it:

```
MikanLauncher.exe
catalog.json             the apps each slot offers
package.json             each bundled component's version
MikanXR/                 the editor
MikanTrack/
MikanStudio/
MikanTap/                the remote sender, in a Windows package
plugins/vnyan/           plugin.json and the plugin's files
plugins/warudo/          plugin.json and the plugin's files
```

`catalog.json` is data. Each entry names an app, its slot, the places to look for it (`bundled`, relative to the launcher, or `steam`, by app id), and the plugin folder it takes, if any. An entry with no sources is found through Browse.

## Plugin zip contract

A plugin repository's release zip has `plugin.json` at its root beside the files it names:

```json
{
    "id": "mikanxr-vnyan",
    "version": "0.2.0",
    "host": "vnyan",
    "files": [
        { "src": "MikanXR_VNyan.dll", "dest": "Items/Assemblies/MikanXR_VNyan.dll" },
        { "src": "mikanxr_shaders.bundle", "dest": "Items/Assemblies/MikanXR/mikanxr_shaders.bundle" }
    ]
}
```

`src` is relative to the zip and `dest` is relative to the host app's install folder, the one holding its executable. Both must be plain relative paths. `host` is the app's id in `catalog.json`.

## Building

`tools/setup-dev-environment.bat` prepares a Windows machine: Git, the MSVC C++ toolset when absent, rustup, the toolchain `rust-toolchain.toml` pins, and cargo-deny. Then:

```sh
cargo run -- --root .
```

`--root <dir>` names the package folder (the launcher's own folder by default), `--settings <file>` names another settings file, and `--status` prints each slot's state and the NVIDIA libraries' state as JSON, as `{"slots": [...], "nvidia": {...}}`, and exits without opening a window. `--fetch-nvidia` downloads the package's NVIDIA libraries when they are missing, following the fetch on the error stream, prints the same JSON, and exits, also without a window.

The icon and logo are embedded at build time from one branding folder, which holds `icon.ico` for the executable and `icon.png` for the window. The build takes the folder the `MIKAN_BRANDING_DIR` environment variable names, else `branding/official/mikanlauncher` when that folder exists, else `branding/generic`, and prints the one it used as a `Branding:` line. The repository carries only the generic set, so a fork builds without anything more. The official art lives in the private `MikanXR/MikanBranding` repository, and `branding/official` is where a checkout of it goes, ignored by git.

In VS Code, F5 builds and debugs the launcher through the configurations in `.vscode/launch.json`, which use the C/C++ extension's debugger. Tests get Run and Debug links above each test from rust-analyzer.

A run against the repository root has no bundled apps or plugins. `tools/dev_package.py` (the "Dev package" task) assembles `package/` from this machine's own builds instead: it links each app's build folder into the tree and copies each plugin's built files in beside a generated `plugin.json`. The "Launcher (package folder)" debug configuration then runs against it.

```sh
python tools/dev_package.py
cargo run -- --root package
```

It looks for each build in a checkout beside this one. A build that lives elsewhere is named on the command line or in `dev_package.local.json` at the repository root, which is not checked in:

```json
{ "mikanxr": "D:/src/MikanXR/build/src/Editor/RelWithDebInfo" }
```

The app folders in that tree are links to the builds, so a rebuilt app is picked up without running the script again. Remove the tree with `python tools/dev_package.py --clean`, which unlinks them, never with a recursive delete. Run the script again after editing `catalog.json` or rebuilding a plugin.

The gates, each also a VS Code task:

```sh
cargo build --workspace
cargo test --workspace
cargo clippy --workspace --all-targets -- -D warnings
cargo fmt --all --check
cargo deny check
```

The drive starts the real apps of a package, proves a second launch starts nothing, and stops them. It opens windows on the desktop, so it runs only when asked for:

```sh
MIKAN_LAUNCHER_DRIVE_ROOT=<package folder> MIKAN_LAUNCHER_DRIVE_SETTINGS=<settings file> cargo test -p mikan-launcher-core --test drive -- --ignored --nocapture
```

## Packaging

`tools/package.py` assembles the package tree for one platform, the host's unless `--platform win64` or `--platform linux64` names it: it fetches the release archive `components.json` pins for each component on that platform, extracts each to its place, and adds the launcher, the catalog, and `package.json`. A component with no archive for the platform, as MikanTap and the VNyan and Warudo plugins have none for Linux, is left out.

```sh
cargo build --release -p mikan-launcher
python tools/package.py --launcher target/release/MikanLauncher.exe --from-dir <folder of locally built zips>
```

`--from-dir` lets an archive built on this machine stand in for a release, and such an archive's own name gives the version `package.json` records. A release download that fails is tried three times. The Package workflow runs the same script on a `v*` tag or by hand, once per platform, and keeps each tree as an artifact. Upload to Steam is not part of it yet. `python tools/test_package.py` runs the script's own tests.

### The itch.io package

`--store steam|itch` names the store the tree is for, `steam` by default. A component that ships a different archive to a store names it in `components.json` under `stores`, by store and then by platform, and that entry stands in for its `assets` in that store's package. MikanStudio names its `_Itch` archives there, which hold no Steam backend and carry the relay service's address. Every other component ships the same archive to every store. A package for a store other than Steam refuses any archive that holds a Steamworks library.

```sh
python tools/package.py --store itch --launcher target/release/MikanLauncher.exe --out package-itch
```

The Package workflow assembles an itch.io tree in each platform's job, after the Steam one and around the same launcher, and keeps them as the `MikanXR-Package-Itch` and `MikanXR-Package-Linux-Itch` artifacts. The Linux one is assembled with `--no-cuda`, which fetches nothing for an NVIDIA tree and leaves the tree at `--cuda-out` as it stands, is checked in the Platform image, and has its launcher started on the runner itself, since an itch.io player runs it with no Steam runtime around it. An itch.io player gets the NVIDIA libraries through the launcher, as [The NVIDIA libraries](#the-nvidia-libraries) describes.

A manual run then hands both trees to butler in the `itch` job. Every such run starts with a dry run, which walks each tree, uploads nothing, and reads no key. The run's `publish_itch` input then names what is pushed, in the `MikanXR` organization alone: `none` by default, `windows`, `linux`, or `all`. A pushed tree goes to the channel the workflow's `ITCH_PROJECT`, `ITCH_CHANNEL_WINDOWS`, and `ITCH_CHANNEL_LINUX` values name, under the launcher's version, with the key in the `BUTLER_API_KEY` secret. A tag never pushes to itch.io. `BUTLER_VERSION` pins the butler release.

```sh
gh workflow run package.yml -f publish_itch=windows
```


### The Linux package

The Linux package is built for Steam Linux Runtime 4.0, the container a Steam title runs in, and runs inside it: the MikanXR editor's Linux build links libraries only that runtime holds. The launcher is built inside the runtime's SDK container through the `MikanXR/MikanSteamRT` submodule at `tools/steamrt`, which needs podman, with this repository's additions in `tools/steamrt-project/`. The container's build tree and package trees are folders under `build-steamrt/`.

```sh
git submodule update --init tools/steamrt
tools/steamrt/run.sh cargo build --release --locked -p mikan-launcher
python3 tools/package.py --platform linux64 --launcher build-steamrt/target/release/MikanLauncher --out build-steamrt/dist/package --from-dir <folder of locally built tarballs>
MIKAN_STEAMRT_IMAGE=platform tools/steamrt/run.sh tools/steamrt/check_platform.sh dist/package
```

A Linux component is a flat `.tar.gz`. Extraction keeps the executable bits and a link that points inside the folder, and refuses an entry or a link that leaves it.

### The NVIDIA libraries

An app that runs its models on an NVIDIA card needs ONNX Runtime's CUDA provider library and the CUDA and cuDNN libraries it loads, about 2.5 GB that no app archive holds. Each such app ships two files at its root instead, `nvidia-runtime.txt` and `fetch-nvidia.sh`, both from the `MikanXR/MikanCommon` repository: the list of the archives those libraries come from, each with its sha256, and the script that fetches a list into a folder from nuget.org and NVIDIA's own site. The script needs `tar`, `xz`, `unzip`, `sha256sum`, and `curl` or `wget`.

The package script reads the list out of each extracted app, refuses a package whose apps ship different lists, and copies the list and the script to the package's root. On Linux it then runs the script once and writes a second tree beside the first, `<out>-cuda` (or the folder `--cuda-out` names). The script runs with none of the run's tokens in its environment. The second tree is the content of the Steam package's optional NVIDIA depot and unpacks over the package folder:

```
nvidia/                  the provider library and the NVIDIA libraries, one copy shared by the apps
nvidia/licenses/         NVIDIA's license texts
nvidia/nvidia-runtime.txt  the list the folder was fetched from
```

Each app loads the NVIDIA libraries from `nvidia/` beside its own folder. ONNX Runtime opens a provider library only from beside its own library, so each app folder needs a link to the provider in `nvidia/`, which the launcher makes.

The launcher handles the rest on the player's machine (`crates/mikan-launcher-core/src/nvidia.rs`):

- The shared folder counts as filled when the list inside it matches the list at the package's root. At start, and after a fetch, every app folder that ships the list gets its link to the shared provider library. An app folder that holds a copy of its own keeps it.

- Where the folder is missing or is another list's, and the machine runs an NVIDIA driver, the window shows an "NVIDIA GPU" row with a Download button, the download's size, and a notice that the libraries are under NVIDIA's license. Without a driver the row is hidden.

- The download runs the package's own script on a worker thread into a staging folder, shows the archive it is on, and puts the staging folder in the shared folder's place only when every archive was fetched and checked. A failure leaves no shared folder and shows the script's reason with a Retry button.

- No download starts while an app runs, since an app reads the libraries as it loads its first model.

A package that came with the folder filled, as a Steam install with the NVIDIA depot does, reads as installed and offers no download. Windows packages have no list, since the Windows apps run their models through DirectML, and show no row.

The drive runs against a Linux package inside the runtime, through the `run` script of the Steam Linux Runtime 4.0 tool a Steam install holds, with the drive's test binary built in the container:

```sh
tools/steamrt/run.sh cargo test -p mikan-launcher-core --test drive --no-run
MIKAN_LAUNCHER_DRIVE_ROOT=<package folder> MIKAN_LAUNCHER_DRIVE_SETTINGS=<settings file> <SteamLinuxRuntime_4>/run -- build-steamrt/target/debug/deps/drive-<hash> --ignored --nocapture
```

The Package workflow checks out `MikanXR/MikanBranding` at its `v2` tag into `branding/official` before the build, with the read-only deploy key in the `MIKAN_BRANDING_DEPLOY_KEY` secret. A run without the secret builds with the generic set, except a tag build under the `MikanXR` owner, which fails when the official set is missing. The CI workflow always builds with the generic set.

Every component in `components.json` is pinned at a release tag. The pins of MikanXR, MikanTrack and MikanStudio name releases that carry a Windows archive and flat Linux tarballs, so both packages assemble from them. `MikanXR/MikanStudio` is a private repository, so its pin names a token of its own (`token_env`): the Package workflow passes the `MIKANSTUDIO_RELEASE_TOKEN` secret, a fine-grained token limited to that repository with read-only Contents, and a run on a developer's machine falls back to its own `gh` sign-in.

## License

The code is under the MIT license in `LICENSE`. The MikanXR name and logo are not covered by that license, and the official icon and logo art is not part of this repository.

## Credits

The development setup script, the lint and release profile settings, and the dependency audit policy follow [aughra](https://github.com/tamarmstrong/aughra) by Tam Armstrong, used under its MIT license.

The window is built with Slint under its royalty-free desktop license. The About dialog carries its attribution.
