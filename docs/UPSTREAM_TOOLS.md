# Portable toolchain

The repository contains scripts and text payloads, not a self-contained Android ROM toolchain. Install the required tools on the Linux-native WSL workspace, or build the pinned upstream sources below. No third-party binary is bundled or relicensed here.

For the alternate advisory versions requested for the WSL workspace, see [docs/ADVISORY_TOOLS.md](ADVISORY_TOOLS.md). That opt-in path uses `setup_advisory_tools.sh` and `$W/advisory-tools`; it does not change the defaults of this document.

The offline planners need Bash, Python 3, and ordinary Linux file utilities. Image extraction and repacking additionally need EROFS, LP/sparse, and ImgKit-Scuti tools. APK inspection optionally uses Android SDK tools. The PowerShell collector is optional and is not needed for offline planning.

## Tool matrix

| Tool | Purpose | Source or installation | License / distribution status | Verification |
|---|---|---|---|---|
| Bash and Python 3 | Shell entry points and offline planners | Ubuntu packages `bash python3` | Ubuntu package licenses; Python is used only from the standard library by the planners | `bash --version`; `python3 --version` |
| `file`, `find`, `grep`, `sed`, core utilities | Inventory and safe path handling | Ubuntu base packages `file findutils grep sed coreutils` | Respective Ubuntu licenses | `file --version`; `command -v find grep sed` |
| EROFS utilities | Inspect and extract EROFS; build only with an explicitly selected Android variant | Ubuntu package `erofs-utils`, or `./setup_upstream_tools.sh --target erofs --apply` | The inspected kernel source uses MIT for most files and GPL-2.0+ OR MIT for `lib`/`include`; retain upstream notices | `mkfs.erofs --version`; `dump.erofs --version`; `fsck.erofs --version` |
| xattr utilities | Read and preserve Android metadata | Ubuntu package `attr` (`getfattr`/`setfattr`) | Ubuntu package license | `getfattr --version` |
| LP and sparse tools | Inspect/unpack LP super images and convert sparse images | `./setup_upstream_tools.sh --target android-tools --apply`, from [nmeum/android-tools](https://github.com/nmeum/android-tools) tag `37.0.1` | Apache-2.0 | `lpdump --help`; `lpunpack --help`; `lpmake --help`; `simg2img --help`; `img2simg --help` |
| ImgKit-Scuti | Current super/EROFS packer and the extraction path already used by the workspace | External source: [Kindness-Kismet/ImgKit-Scuti](https://github.com/Kindness-Kismet/ImgKit-Scuti), inspected commit `571e7cd73481379123265bbfb76af6c54400c8f6` | **No license was detected.** Do not copy, bundle, or relicense its binaries or source. The user must provide a legally usable installation and resolve redistribution terms before it can be included | `imgkit_scuti --help`; `imgkit_scuti unpack --help`; `imgkit_scuti pack --help` |
| AOSP EROFS `WITH_ANDROID` variant | Android `fs_config`/`file_contexts` support in `mkfs.erofs` | Official [AOSP `platform/external/erofs-utils`](https://android.googlesource.com/platform/external/erofs-utils), built in an initialized AOSP/Soong tree | Retain the AOSP/upstream notices; this is a separate build, not the generic Ubuntu package | Inspect the built tool's help for `--fs-config-file` and `--file-contexts-file` |
| `aapt` / `aapt2` | Offline APK package, permission, and badging inspection | Ubuntu packages `aapt` and, where provided, `aapt2`; otherwise Android SDK Build-tools | Android SDK/AOSP tools are Apache-2.0; use the license supplied by the selected SDK | `aapt version`; `aapt2 version`; run `aapt dump badging` on a test APK |
| `apksigner` | Optional APK signature verification | Ubuntu package `apksigner`, or Android SDK Build-tools, with a Java runtime | Apache-2.0 for the Android tool; JDK has its own license | `apksigner verify --help`; verify a known test APK |
| Java runtime/JDK | Required by `apksigner` and some SDK tools | Ubuntu package `openjdk-17-jdk` or `default-jdk` | Use the Ubuntu/OpenJDK license notices | `java -version` |
| PowerShell 7 | Optional read-only ADB collector | [PowerShell releases](https://github.com/PowerShell/PowerShell/releases); not required by the offline planners | MIT | `pwsh --version` |

Ubuntu release package availability must be checked on the installed release. This workspace is Ubuntu 25.10 Questing; do not assume that a package available in another release is available here:

```bash
apt-cache policy bash python3 erofs-utils attr file aapt aapt2 apksigner openjdk-17-jdk
```

If `aapt2` is not packaged, install Android SDK Build-tools and select its `aapt2`/`apksigner` binaries explicitly. Do not silently substitute a different tool.

A minimal distribution-package installation, when those packages are available, is:

```bash
sudo apt-get update
sudo apt-get install -y --no-install-recommends \
  bash python3 file findutils grep sed coreutils \
  erofs-utils attr aapt apksigner openjdk-17-jdk
```

The source-build helper performs its own package installation and is dry-run by default:

```bash
cd /home/end/work/p2_plus_2026
export W=/home/end/work/p2_plus_2026
./setup_upstream_tools.sh --target all
./setup_upstream_tools.sh --target all --apply
source "$W/upstream-tools/env.sh"
```

## Pinned source builds

| Component | Repository | Reviewed ref |
|---|---|---|
| EROFS utilities | `https://git.kernel.org/pub/scm/linux/kernel/git/xiang/erofs-utils.git` | `0538bc065ae05b2714dca9e9a13e26a04bfb48ad` |
| Android command-line tools | `https://github.com/nmeum/android-tools.git` | tag `37.0.1`, commit `376103af28f505d73b3a7fceec21d3c3af549c43` |
| ImgKit-Scuti, external prerequisite only | `https://github.com/Kindness-Kismet/ImgKit-Scuti.git` | commit `571e7cd73481379123265bbfb76af6c54400c8f6` |

For an installation the user is authorized to use, ImgKit-Scuti can be built from source with a Rust toolchain that supports edition 2024:

```bash
git clone https://github.com/Kindness-Kismet/ImgKit-Scuti.git /absolute/path/to/imgkit-scuti
git -C /absolute/path/to/imgkit-scuti checkout --detach 571e7cd73481379123265bbfb76af6c54400c8f6
cargo build --release --manifest-path /absolute/path/to/imgkit-scuti/Cargo.toml
export IMG=/absolute/path/to/imgkit-scuti/target/release/imgkit_scuti
```

This build instruction is not a license grant. The missing license must be resolved before redistributing the resulting binary or incorporating it into this repository.

## Environment selection

Set paths explicitly rather than relying on another kitchen's directory layout:

```bash
export W=/home/end/work/p2_plus_2026
export STOCK_ROM=/absolute/path/to/read-only/stock/images
export SUPER_IMG="$STOCK_ROM/super.img"
export IMG=/absolute/path/to/imgkit_scuti
export AAPT=/absolute/path/to/aapt
source ./envsetup.sh
p2_env_check
```

The generated `$W/upstream-tools/env.sh` exports `MAKE_EROFS`, `DUMP_EROFS`, `FSCK_EROFS`, `LPDUMP`, `LPUNPACK`, `SIMG2IMG`, and `IMG2SIMG` for the selected targets. The Android-tools project names the JSON/text LP utility `lpdump`; an existing executable named `lpdumps` must be identified separately rather than assumed to be the same program.

## Build scope and verification limits

Generic `mkfs.erofs` does not enable `WITH_ANDROID` and does not provide AOSP `--fs-config-file`. Use the AOSP/Soong variant when Android metadata inputs are required. The source-build script has been syntax- and dry-run-tested; its native build and a real-image round trip must still be run in WSL.

Before any real content apply or repack, complete the roadmap gates: verify stock provenance, preserve original images, and pass a no-change EROFS/super round trip with metadata comparison. These tools do not flash a device, patch vbmeta, erase data, or authorize a ROM build.
