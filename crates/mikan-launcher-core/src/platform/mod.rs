//! The calls each platform spells its own way.

#[cfg(windows)]
mod windows;

/// The name the catalog files a path under for the platform this build runs on.
#[must_use]
pub const fn key() -> &'static str {
    if cfg!(windows) {
        "windows"
    } else if cfg!(target_os = "macos") {
        "macos"
    } else {
        "linux"
    }
}

/// Makes `link` a symbolic link to `target`, which is read from the link's own folder
/// when it is relative.
///
/// # Errors
///
/// When the link cannot be made, and always on a platform whose packages use none.
pub fn link_file(target: &std::path::Path, link: &std::path::Path) -> std::io::Result<()> {
    #[cfg(unix)]
    {
        std::os::unix::fs::symlink(target, link)
    }

    #[cfg(not(unix))]
    {
        let _ = (target, link);

        Err(std::io::ErrorKind::Unsupported.into())
    }
}

/// Whether the machine runs an NVIDIA driver, which is what the NVIDIA libraries of a
/// package need under them.
#[must_use]
pub fn nvidia_driver_loaded() -> bool {
    // The driver's kernel module lists itself here
    cfg!(target_os = "linux") && std::path::Path::new("/proc/driver/nvidia/version").exists()
}

/// Asks a process to close the way its user would, by its windows. Returns whether the
/// request reached any window. A platform with no such call returns false, and the caller
/// falls back to a signal.
#[must_use]
pub fn request_close(pid: u32) -> bool {
    #[cfg(windows)]
    {
        windows::request_close(pid)
    }

    #[cfg(not(windows))]
    {
        let _ = pid;

        false
    }
}
