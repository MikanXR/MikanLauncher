# What tools/steamrt/run.sh takes from this repository.

# The name of the container image built from the SDK image and provision.sh
STEAMRT_IMAGE_NAME="mikanlauncher-steamrt4"

# The folders the container keeps for itself, under build-steamrt/ on the host: cargo's
# build tree, which holds binaries linked for the runtime, and the package trees
STEAMRT_TREES=(target dist)

# The Rust toolchain provision.sh installs sits outside the home folder, which is a host
# folder mounted in at run time. Cargo's own home stays in that home folder, so the
# crates it downloads are kept between runs.
STEAMRT_PODMAN_ARGS=(--env RUSTUP_HOME=/opt/rustup)
