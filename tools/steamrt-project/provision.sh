#!/bin/sh
# The additions the build needs over the steamrt4 SDK image, run once as root inside it
# while tools/steamrt/run.sh builds the image.

set -eu

export DEBIAN_FRONTEND=noninteractive

# The window toolkit's font lookup and keyboard handling link these
apt-get update
apt-get install -y --no-install-recommends libfontconfig1-dev libxkbcommon-dev
rm -rf /var/lib/apt/lists/*

# The compiler rust-toolchain.toml pins, with its components, where every user of the
# container can read it. The version here follows that file: with another one cargo would
# try to install the pinned toolchain into this folder at build time, which it cannot write.
export RUSTUP_HOME=/opt/rustup
export CARGO_HOME=/opt/cargo
curl --proto '=https' --tlsv1.2 --fail --silent --show-error https://sh.rustup.rs \
	| sh -s -- -y --no-modify-path --profile minimal --default-toolchain 1.98.1 --component rustfmt --component clippy
chmod -R a+rX /opt/rustup /opt/cargo
ln -s /opt/cargo/bin/* /usr/local/bin/
