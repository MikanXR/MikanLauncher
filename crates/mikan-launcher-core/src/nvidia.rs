//! The libraries an app needs beside it to run its models on an NVIDIA card: whether the
//! package holds them, and fetching them when it does not.
//!
//! A package whose apps can use them carries, at its root, the list of archives they
//! come from and the script that fetches that list into a folder. The libraries live in
//! one folder the apps share, beside the app folders, with the list they were fetched
//! from kept among them. ONNX Runtime opens its CUDA provider library only from beside
//! its own library, so each app folder holds a link to the shared copy.

use std::fs;
use std::io::{self, BufRead, BufReader};
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::sync::{Arc, Mutex, PoisonError};
use std::thread;

use crate::platform;

/// The list of archives, at the package's root, in each app's folder, and in the shared
/// folder once it is filled.
pub const MANIFEST_NAME: &str = "nvidia-runtime.txt";

/// The script that fetches a list into a folder, at the package's root.
pub const SCRIPT_NAME: &str = "fetch-nvidia.sh";

/// The folder the apps share, under the package's root.
pub const SHARED_DIR: &str = "nvidia";

/// Where a fetch gathers the libraries before they take the shared folder's place.
const STAGING_DIR: &str = ".nvidia-fetch";

/// The folder NVIDIA's license texts go to, under the shared folder.
const LICENSES_DIR: &str = "licenses";

/// The library each app folder links to the shared copy of.
const PROVIDER_NAME: &str = "libonnxruntime_providers_cuda.so";

/// What the script prints ahead of each line of its progress.
const PROGRESS_PREFIX: &str = "fetch-nvidia: ";

/// Where the package stands with the libraries.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum State {
    /// The package carries no list or no script, or this platform's apps use none.
    Unavailable,
    /// The shared folder holds what the package's list names.
    Present,
    /// A fetch is under way. Holds what it last reported.
    Fetching(String),
    /// The machine has no NVIDIA driver, so the libraries would go unused.
    NoDriver,
    /// The libraries are missing, or are those of another list.
    Absent,
    /// The last fetch failed. Holds the reason.
    Failed(String),
}

/// A fetch on its worker thread, as the hub's thread sees it.
#[derive(Debug)]
struct Job {
    progress: String,
    outcome: Option<Result<(), String>>,
}

/// The package's NVIDIA libraries.
#[derive(Debug)]
pub struct Libraries {
    package_root: PathBuf,
    driver: bool,
    job: Option<Arc<Mutex<Job>>>,
    failure: Option<String>,
}

impl Libraries {
    /// Reads the package's state. `driver` is whether the machine has an NVIDIA driver.
    /// A fetch a closed launcher left unfinished is cleared away, and each app folder is
    /// given its link when the shared folder is already filled.
    #[must_use]
    pub fn open(package_root: &Path, driver: bool) -> Self {
        let mut libraries = Self {
            package_root: package_root.to_owned(),
            driver,
            job: None,
            failure: None,
        };

        // Nothing to clear is the usual case
        let _ = fs::remove_dir_all(libraries.package_root.join(STAGING_DIR));

        libraries.link_apps();

        libraries
    }

    /// Where the package stands.
    #[must_use]
    pub fn state(&self) -> State {
        if cfg!(windows) || !self.manifest().is_file() || !self.script().is_file() {
            return State::Unavailable;
        }

        if let Some(job) = &self.job {
            let job = job.lock().unwrap_or_else(PoisonError::into_inner);

            return State::Fetching(job.progress.clone());
        }

        if self.present() {
            State::Present
        } else if !self.driver {
            State::NoDriver
        } else if let Some(reason) = &self.failure {
            State::Failed(reason.clone())
        } else {
            State::Absent
        }
    }

    /// The bytes a fetch downloads: the sizes the list gives its archives.
    #[must_use]
    pub fn download_bytes(&self) -> u64 {
        archives(&fs::read_to_string(self.manifest()).unwrap_or_default())
            .map(|(size, _)| size)
            .sum()
    }

    /// Starts a fetch on a worker thread, when the libraries are missing and none runs.
    pub fn start_fetch(&mut self) {
        if !matches!(self.state(), State::Absent | State::Failed(_)) {
            return;
        }

        let job = Arc::new(Mutex::new(Job {
            progress: "starting".to_owned(),
            outcome: None,
        }));
        let root = self.package_root.clone();

        self.failure = None;
        self.job = Some(job.clone());

        thread::spawn(move || {
            let outcome = fetch(&root, &job);

            job.lock().unwrap_or_else(PoisonError::into_inner).outcome = Some(outcome);
        });
    }

    /// Collects a fetch that has ended. Returns whether one had.
    pub fn poll(&mut self) -> bool {
        let Some(job) = &self.job else {
            return false;
        };

        let Some(outcome) = job
            .lock()
            .unwrap_or_else(PoisonError::into_inner)
            .outcome
            .take()
        else {
            return false;
        };

        self.job = None;

        match outcome {
            Ok(()) => self.link_apps(),
            Err(reason) => self.failure = Some(reason),
        }

        true
    }

    fn manifest(&self) -> PathBuf {
        self.package_root.join(MANIFEST_NAME)
    }

    fn script(&self) -> PathBuf {
        self.package_root.join(SCRIPT_NAME)
    }

    /// Whether the shared folder holds the libraries of the package's own list.
    fn present(&self) -> bool {
        let fetched = self.package_root.join(SHARED_DIR).join(MANIFEST_NAME);

        match (fs::read(self.manifest()), fs::read(fetched)) {
            (Ok(wanted), Ok(held)) => wanted == held,
            _ => false,
        }
    }

    /// Gives every app folder that ships the list a link to the shared provider library,
    /// where the shared folder is filled and the app folder holds none of its own.
    fn link_apps(&mut self) {
        if !self.present() {
            return;
        }

        let Ok(entries) = fs::read_dir(&self.package_root) else {
            return;
        };

        for folder in entries.flatten().map(|entry| entry.path()) {
            let link = folder.join(PROVIDER_NAME);

            // A file already there is the app's own copy, or the link itself
            if !folder.join(MANIFEST_NAME).is_file() || link.symlink_metadata().is_ok() {
                continue;
            }

            let target = Path::new("..").join(SHARED_DIR).join(PROVIDER_NAME);

            if let Err(error) = platform::link_file(&target, &link) {
                self.failure = Some(format!("{} could not be linked: {error}", link.display()));
            }
        }
    }
}

/// The size and the address of each archive a list names. A blank line and a line that
/// starts with `#` name none.
fn archives(list: &str) -> impl Iterator<Item = (u64, &str)> {
    list.lines().filter_map(|line| {
        let mut fields = line.split_whitespace();
        let hash = fields.next().filter(|hash| !hash.starts_with('#'))?;
        let size = fields.next()?.parse().ok()?;
        let address = fields.next()?;

        (!hash.is_empty()).then_some((size, address))
    })
}

/// Runs the package's script over its list into the staging folder, then puts that
/// folder in the shared folder's place. A failure leaves the shared folder as it was.
fn fetch(root: &Path, job: &Mutex<Job>) -> Result<(), String> {
    let manifest = root.join(MANIFEST_NAME);
    let staging = root.join(STAGING_DIR);
    let shared = root.join(SHARED_DIR);

    let total = archives(&fs::read_to_string(&manifest).unwrap_or_default()).count();
    let outcome = run_script(root, &manifest, &staging, total, job).and_then(|()| {
        let describe = |error: io::Error| error.to_string();

        fs::copy(&manifest, staging.join(MANIFEST_NAME)).map_err(describe)?;

        if shared.exists() {
            fs::remove_dir_all(&shared).map_err(describe)?;
        }

        fs::rename(&staging, &shared).map_err(describe)
    });

    if outcome.is_err() {
        let _ = fs::remove_dir_all(&staging);
    }

    outcome
}

/// Runs the script to its end, passing each line of its progress to the job.
fn run_script(
    root: &Path,
    manifest: &Path,
    staging: &Path,
    total: usize,
    job: &Mutex<Job>,
) -> Result<(), String> {
    let _ = fs::remove_dir_all(staging);

    let mut child = Command::new("bash")
        .arg(root.join(SCRIPT_NAME))
        .arg(manifest)
        .arg(staging)
        .arg(staging.join(LICENSES_DIR))
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .map_err(|error| format!("the fetch script could not be started: {error}"))?;

    // The script writes a line as it starts each archive. Its errors are a line or two,
    // which the pipe holds until the output is collected below.
    let mut started = 0;

    if let Some(output) = child.stdout.take() {
        for line in BufReader::new(output).lines().map_while(Result::ok) {
            // Only the line the script writes as it starts an archive is progress
            let Some(report) = line
                .strip_prefix(PROGRESS_PREFIX)
                .filter(|report| report.ends_with("MiB)"))
            else {
                continue;
            };

            started += 1;
            job.lock().unwrap_or_else(PoisonError::into_inner).progress =
                format!("{started} of {total}, {report}");
        }
    }

    let output = child
        .wait_with_output()
        .map_err(|error| format!("the fetch script could not be followed: {error}"))?;

    if output.status.success() {
        return Ok(());
    }

    let errors = String::from_utf8_lossy(&output.stderr);
    let reason = errors
        .lines()
        .rev()
        .find(|line| !line.trim().is_empty())
        .map_or("the fetch script failed", |line| {
            line.strip_prefix(PROGRESS_PREFIX).unwrap_or(line)
        });

    Err(reason.to_owned())
}

#[cfg(test)]
mod tests {
    use super::archives;

    #[test]
    fn a_list_names_its_archives_and_skips_comments_and_blank_lines() {
        let list = "# a comment\n\nabc 100 https://example.org/one.tar.xz\n#\ndef 250 https://example.org/two.nupkg\nnot-a-line\n";

        assert_eq!(
            archives(list).collect::<Vec<_>>(),
            [
                (100, "https://example.org/one.tar.xz"),
                (250, "https://example.org/two.nupkg")
            ]
        );
    }
}
