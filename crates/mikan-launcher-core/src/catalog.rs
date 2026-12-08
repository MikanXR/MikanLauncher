//! The app catalog: which apps the launcher offers in each slot and where each one is
//! looked for. It is data shipped beside the launcher, so adding an app needs no rebuild.

use std::collections::BTreeMap;
use std::path::{Path, PathBuf};

use serde::{Deserialize, Serialize};

use crate::LoadError;

/// The catalog's file name, beside the launcher.
pub const CATALOG_NAME: &str = "catalog.json";

/// One of the launcher's rows.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Deserialize, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum Slot {
    Editor,
    Tracking,
    Renderer,
    Sender,
}

impl Slot {
    /// Every slot, in the order they are shown and launched.
    pub const ALL: [Self; 4] = [Self::Editor, Self::Tracking, Self::Renderer, Self::Sender];

    /// The slot's position in [`Slot::ALL`].
    #[must_use]
    pub const fn index(self) -> usize {
        match self {
            Self::Editor => 0,
            Self::Tracking => 1,
            Self::Renderer => 2,
            Self::Sender => 3,
        }
    }

    /// The name the settings file stores a slot's selection under.
    #[must_use]
    pub const fn key(self) -> &'static str {
        match self {
            Self::Editor => "editor",
            Self::Tracking => "tracking",
            Self::Renderer => "renderer",
            Self::Sender => "sender",
        }
    }

    /// The row's heading.
    #[must_use]
    pub const fn title(self) -> &'static str {
        match self {
            Self::Editor => "MikanXR",
            Self::Tracking => "Tracking App",
            Self::Renderer => "Character Renderer",
            Self::Sender => "Remote Sender",
        }
    }
}

/// A path the catalog gives once for every platform, or once per platform under the names
/// [`crate::platform::key`] returns. An app that does not exist on a platform has no entry
/// for it.
#[derive(Debug, Clone, PartialEq, Eq, Deserialize)]
#[serde(untagged)]
pub enum PlatformPath {
    Every(PathBuf),
    Each(BTreeMap<String, PathBuf>),
}

impl PlatformPath {
    /// The path on one platform, when the catalog has one for it.
    #[must_use]
    pub fn on(&self, platform: &str) -> Option<&Path> {
        match self {
            Self::Every(path) => Some(path),
            Self::Each(paths) => paths.get(platform).map(PathBuf::as_path),
        }
    }
}

/// A place an app's executable may be found without asking the user.
#[derive(Debug, Clone, PartialEq, Eq, Deserialize)]
#[serde(tag = "kind", rename_all = "snake_case")]
pub enum Source {
    /// Shipped in the package: `exe` is relative to the launcher's folder. `start`, beside
    /// it, is the script the app is started through where it has one. The script ends by
    /// becoming the executable, so the running app is still found by `exe`.
    Bundled {
        exe: PlatformPath,
        #[serde(default)]
        start: Option<PlatformPath>,
    },
    /// Installed through Steam: `exe` is relative to the app's install folder.
    Steam { app_id: u32, exe: PlatformPath },
}

impl Source {
    /// The executable's path, per platform.
    #[must_use]
    pub const fn exe(&self) -> &PlatformPath {
        match self {
            Self::Bundled { exe, .. } | Self::Steam { exe, .. } => exe,
        }
    }
}

/// One app the launcher can start.
#[derive(Debug, Clone, PartialEq, Eq, Deserialize)]
pub struct AppEntry {
    pub id: String,
    pub name: String,
    pub slot: Slot,
    /// Tried in order. An app with none is found only through Browse.
    #[serde(default)]
    pub sources: Vec<Source>,
    /// Arguments the app is started with.
    #[serde(default)]
    pub args: Vec<String>,
    /// The folder under the package's `plugins/` holding the `MikanXR` plugin for this app.
    #[serde(default)]
    pub plugin: Option<String>,
}

impl AppEntry {
    /// Whether the app can be found on a platform: through Browse when it has no
    /// sources, and otherwise through a source with a path there.
    #[must_use]
    pub fn runs_on(&self, platform: &str) -> bool {
        self.sources.is_empty()
            || self
                .sources
                .iter()
                .any(|source| source.exe().on(platform).is_some())
    }
}

/// Every app the launcher offers.
#[derive(Debug, Clone, PartialEq, Eq, Deserialize)]
pub struct Catalog {
    pub apps: Vec<AppEntry>,
}

impl Catalog {
    /// Reads the catalog file.
    ///
    /// # Errors
    ///
    /// When the file is absent, unreadable, malformed, or names the same app id twice.
    pub fn load(path: &Path) -> Result<Self, LoadError> {
        let catalog: Self = crate::read_json(path)?;

        for (index, app) in catalog.apps.iter().enumerate() {
            if catalog.apps[..index].iter().any(|other| other.id == app.id) {
                return Err(LoadError::Invalid {
                    path: path.to_owned(),
                    reason: format!("the app id \"{}\" appears twice", app.id),
                });
            }
        }

        Ok(catalog)
    }

    /// The apps offered in one slot, in catalog order.
    pub fn apps_for(&self, slot: Slot) -> impl Iterator<Item = &AppEntry> {
        self.apps.iter().filter(move |app| app.slot == slot)
    }

    /// The slots that get a row on a platform: those with an app that can be found
    /// there. A slot whose every app exists only elsewhere would offer nothing.
    #[must_use]
    pub fn slots_on(&self, platform: &str) -> Vec<Slot> {
        Slot::ALL
            .into_iter()
            .filter(|slot| self.apps_for(*slot).any(|app| app.runs_on(platform)))
            .collect()
    }

    /// The app with this id, when it belongs to the slot.
    #[must_use]
    pub fn find(&self, slot: Slot, id: &str) -> Option<&AppEntry> {
        self.apps_for(slot).find(|app| app.id == id)
    }
}
