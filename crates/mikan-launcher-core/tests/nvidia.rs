//! The package's NVIDIA libraries: what the window is told about them, the fetch, and the
//! links the app folders get.

mod common;

use std::path::Path;

use mikan_launcher_core::hub::Hub;

fn open(root: &Path, driver: bool) -> Hub {
    Hub::open(
        root,
        &root.join("settings.json"),
        common::nvidia_environment(driver),
    )
    .expect("the hub opens")
}

#[test]
fn package_without_a_list_shows_nothing() {
    let folder = tempfile::tempdir().expect("a temporary folder");
    let root = folder.path().join("package");

    common::package(&root);

    let view = open(&root, true).nvidia_view();

    assert_eq!(view.state, "unavailable");
    assert!(!view.shown);
    assert!(view.action.is_none());
}

/// The fetch is a shell script and the links are symbolic links, so the rest is the
/// behavior of a Linux package.
#[cfg(unix)]
mod fetch {
    use std::fs;
    use std::os::unix::fs::PermissionsExt;
    use std::path::Path;
    use std::time::{Duration, Instant};

    use mikan_launcher_core::hub::{Hub, NvidiaAction};

    use super::{common, open};

    /// A list of one archive of a gigabyte and a half.
    const LIST: &str = "# a comment\nabc 1500000000 https://example.org/one.tar.xz\n";

    /// Stands in for the fetch script: it reports an archive and fills the two folders.
    const SCRIPT: &str = r#"#!/usr/bin/env bash
set -euo pipefail
echo "fetch-nvidia: one (1430 MiB)"
mkdir -p "$2" "$3"
echo provider > "$2/libonnxruntime_providers_cuda.so"
echo library > "$2/libcudart.so.12"
echo license > "$3/license.txt"
echo "fetch-nvidia: the libraries are in $2"
"#;

    const FAILING_SCRIPT: &str = r#"#!/usr/bin/env bash
mkdir -p "$2"
echo partial > "$2/libcudart.so.12"
echo "fetch-nvidia: one does not match its sha256, so nothing is taken from it" >&2
exit 1
"#;

    /// A package that ships the list and a script, with two apps that ship the list and
    /// one folder that does not.
    fn package(root: &Path, script: &str) {
        common::package(root);
        common::write(&root.join("nvidia-runtime.txt"), LIST);
        common::write(&root.join("fetch-nvidia.sh"), script);
        fs::set_permissions(
            root.join("fetch-nvidia.sh"),
            fs::Permissions::from_mode(0o755),
        )
        .expect("the script is made runnable");
        common::write(&root.join("MikanXR").join("nvidia-runtime.txt"), LIST);
        common::write(&root.join("MikanTrack").join("nvidia-runtime.txt"), LIST);
        common::write(&root.join("MikanStudio").join("mikan-studio"), "");
    }

    /// Ticks the hub until the fetch has ended.
    fn finish(hub: &mut Hub) {
        let started = Instant::now();

        while hub.nvidia_view().state == "fetching" {
            assert!(
                started.elapsed() < Duration::from_secs(30),
                "the fetch ends"
            );
            std::thread::sleep(Duration::from_millis(20));
            hub.tick();
        }
    }

    #[test]
    fn missing_libraries_offer_a_download_only_under_a_driver() {
        let folder = tempfile::tempdir().expect("a temporary folder");
        let root = folder.path().join("package");

        package(&root, SCRIPT);

        let view = open(&root, false).nvidia_view();

        assert_eq!(view.state, "no_driver");
        assert!(!view.shown);

        let view = open(&root, true).nvidia_view();

        assert_eq!(view.state, "absent");
        assert!(view.shown);
        assert_eq!(view.action, Some(NvidiaAction::Download));
        assert!(view.action_enabled);
        assert!(view.text.contains("1.5 GB"), "{}", view.text);
        assert!(view.notice.contains("license"), "{}", view.notice);
    }

    #[test]
    fn fetch_fills_the_shared_folder_and_links_each_app_to_it() {
        let folder = tempfile::tempdir().expect("a temporary folder");
        let root = folder.path().join("package");

        package(&root, SCRIPT);

        let mut hub = open(&root, true);

        hub.start_nvidia_fetch();
        finish(&mut hub);

        let view = hub.nvidia_view();

        assert_eq!(view.state, "present", "{}", view.text);
        assert!(view.action.is_none());

        let shared = root.join("nvidia");

        assert_eq!(
            fs::read_to_string(shared.join("libcudart.so.12")).expect("the library"),
            "library\n"
        );
        assert!(shared.join("licenses").join("license.txt").is_file());
        assert_eq!(
            fs::read_to_string(shared.join("nvidia-runtime.txt")).expect("the list"),
            LIST
        );
        assert!(!root.join(".nvidia-fetch").exists());

        for app in ["MikanXR", "MikanTrack"] {
            let link = root.join(app).join("libonnxruntime_providers_cuda.so");

            assert!(
                link.symlink_metadata()
                    .expect("the link")
                    .file_type()
                    .is_symlink()
            );
            assert_eq!(
                fs::read_to_string(&link).expect("the link reads"),
                "provider\n"
            );
        }

        assert!(
            !root
                .join("MikanStudio")
                .join("libonnxruntime_providers_cuda.so")
                .exists(),
            "an app that ships no list gets no link"
        );
    }

    #[test]
    fn failed_fetch_names_its_reason_and_leaves_no_shared_folder() {
        let folder = tempfile::tempdir().expect("a temporary folder");
        let root = folder.path().join("package");

        package(&root, FAILING_SCRIPT);

        let mut hub = open(&root, true);

        hub.start_nvidia_fetch();
        finish(&mut hub);

        let view = hub.nvidia_view();

        assert_eq!(view.state, "failed");
        assert!(
            view.text.contains("does not match its sha256"),
            "{}",
            view.text
        );
        assert_eq!(view.action, Some(NvidiaAction::Retry));
        assert!(!root.join("nvidia").exists());
        assert!(!root.join(".nvidia-fetch").exists());
    }

    #[test]
    fn filled_shared_folder_is_present_and_gets_its_links_at_open() {
        let folder = tempfile::tempdir().expect("a temporary folder");
        let root = folder.path().join("package");

        package(&root, SCRIPT);
        common::write(&root.join("nvidia").join("nvidia-runtime.txt"), LIST);
        common::write(
            &root.join("nvidia").join("libonnxruntime_providers_cuda.so"),
            "shared",
        );
        // An app that fetched its own copy keeps it
        common::write(
            &root
                .join("MikanTrack")
                .join("libonnxruntime_providers_cuda.so"),
            "its own",
        );

        // No driver: a package that came with the libraries still reads as holding them
        let hub = open(&root, false);

        assert_eq!(hub.nvidia_view().state, "present");
        assert_eq!(
            fs::read_to_string(
                root.join("MikanXR")
                    .join("libonnxruntime_providers_cuda.so")
            )
            .expect("the link reads"),
            "shared"
        );
        assert_eq!(
            fs::read_to_string(
                root.join("MikanTrack")
                    .join("libonnxruntime_providers_cuda.so")
            )
            .expect("the file reads"),
            "its own"
        );
    }

    #[test]
    fn libraries_of_another_list_read_as_missing() {
        let folder = tempfile::tempdir().expect("a temporary folder");
        let root = folder.path().join("package");

        package(&root, SCRIPT);
        common::write(
            &root.join("nvidia").join("nvidia-runtime.txt"),
            "an older list\n",
        );

        let mut hub = open(&root, true);

        assert_eq!(hub.nvidia_view().state, "absent");

        hub.start_nvidia_fetch();
        finish(&mut hub);

        assert_eq!(hub.nvidia_view().state, "present");
        assert_eq!(
            fs::read_to_string(root.join("nvidia").join("nvidia-runtime.txt")).expect("the list"),
            LIST
        );
    }
}
