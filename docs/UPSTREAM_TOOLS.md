# Upstream toolchain environment

`setup_upstream_tools.sh` builds tools from upstream source into a workspace-local prefix. It does not copy Scuti binaries and does not flash or modify a ROM.

## Sources and defaults

| Component | Source | Default ref | License / scope |
|---|---|---|---|
| EROFS utilities | [kernel.org `xiang/erofs-utils`](https://git.kernel.org/pub/scm/linux/kernel/git/xiang/erofs-utils.git) | `0538bc065ae05b2714dca9e9a13e26a04bfb48ad` | The inspected upstream `COPYING` uses MIT for most files and GPL-2.0+ OR MIT for `lib`/`include`; retain the upstream notices. |
| Android tools | [nmeum `android-tools`](https://github.com/nmeum/android-tools) | `37.0.1` | Apache-2.0. This is the upstream CMake packaging of AOSP command-line tools, not a replacement for an AOSP Soong build. |

The defaults are pinned to the latest refs inspected while writing this document. Override `EROFS_UTILS_REF`, `ANDROID_TOOLS_REF`, `EROFS_UTILS_REPO`, or `ANDROID_TOOLS_REPO` to select another reviewed source. A moving branch is not used implicitly.

## Dry run and apply

```bash
cd /home/end/work/p2_plus_2026
export W=/home/end/work/p2_plus_2026

./setup_upstream_tools.sh --target all
./setup_upstream_tools.sh --target all --apply
source "$W/upstream-tools/env.sh"
```

The dry run only prints the package, clone, configure, build, and environment plan. Apply mode requires root for `apt-get`, uses Linux-native storage, and installs into `$W/upstream-tools/prefix`. `TOOL_ROOT`, `JOBS`, and the source ref variables can be set before invocation.

Individual targets are available:

```bash
./setup_upstream_tools.sh --target erofs --apply
./setup_upstream_tools.sh --target android-tools --apply
```

The generated `env.sh` exports `MAKE_EROFS`, `DUMP_EROFS`, `FSCK_EROFS`, `LPDUMP`, `LPUNPACK`, `SIMG2IMG`, and `IMG2SIMG` for the selected targets. `envsetup.sh` also sources `$W/upstream-tools/env.sh` automatically when it exists.

## Build scope and AOSP limitation

The generic EROFS build provides `mkfs.erofs`, `dump.erofs`, and `fsck.erofs` with the configured compression and inspection features. It does **not** enable `WITH_ANDROID`, so it does not provide the AOSP `--fs-config-file` interface.

Android fs-config support is present in the official [AOSP `external/erofs-utils`](https://android.googlesource.com/platform/external/erofs-utils) `Android.bp`, which defines `WITH_ANDROID` and its AOSP dependencies. That variant must be built in an initialized AOSP/Soong tree, for example with the `mkfs.erofs`, `dump.erofs`, and `fsck.erofs` modules. The generic Ubuntu script deliberately does not claim to provide that variant.

The Android-tools target provides the LP and sparse utilities, including `lpmake`, `lpunpack`, `lpdump`, `simg2img`, and `img2simg`. It does not replace `imgkit_scuti` for super packing.

## Verification

```bash
"$W/upstream-tools/prefix/bin/mkfs.erofs" --version
"$W/upstream-tools/prefix/bin/dump.erofs" --version
"$W/upstream-tools/prefix/bin/fsck.erofs" --version
for tool in lpmake lpunpack lpdump simg2img img2simg; do
    test -x "$W/upstream-tools/prefix/bin/$tool" || exit 1
done
```

The development sandbox validates the script's syntax and dry-run plan; the network build and real-image round trip must be run in the WSL workspace.
