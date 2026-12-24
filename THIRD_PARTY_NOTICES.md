# Third-party notices

This file records attribution and license information for projects consulted or used as external tools during development of this repository. It does not grant permission to redistribute third-party software, and it does not relicense any third-party project.

No third-party binaries are bundled by this change. Each project remains under its own license and terms. License identifiers below are the licenses detected from the projects' GitHub metadata at the time this notice was written; projects marked **not detected** must have their license and source-availability terms verified before copying or redistributing their code or binaries.

## Projects

| Project | Detected license | Use in this project |
|---|---|---|
| [TIK](https://github.com/ColdWindScholar/TIK) | GPL-3.0 | Magic-number and Android image format reference |
| [ext4](https://github.com/cubinator/ext4) | GPL-3.0 | ext4 metadata and extraction reference |
| [android-tools](https://github.com/nmeum/android-tools) | Apache-2.0 | Android command-line tool reference |
| [Android_boot_image_editor](https://github.com/cfig/Android_boot_image_editor) | Apache-2.0 | boot, vbmeta, and vendor_boot image reference |
| [f2fsUnpack](https://github.com/thka2016/f2fsUnpack) | Not detected | F2FS extraction reference only; verify before redistribution |
| [payload-dumper-go](https://github.com/ssut/payload-dumper-go) | Apache-2.0 | OTA payload extraction reference |
| [erofs-utils](https://github.com/sekaiacg/erofs-utils) | GPL-2.0 | EROFS extraction and inspection reference; external tools are not bundled here |
| [erofs-tools releases](https://github.com/sekaiacg/erofs-tools/releases/tag/v1.9.4-261112) | GPL-2.0 detected in repository metadata | Optional external advisory release `v1.9.4-261112`; downloads are hash-checked and not bundled |
| [kernel.org `xiang/erofs-utils`](https://git.kernel.org/pub/scm/linux/kernel/git/xiang/erofs-utils.git) | MIT; GPL-2.0+ OR MIT for `lib`/`include` in the inspected upstream | Optional source-build input; upstream license and source notices must be retained |
| [7-Zip](https://github.com/ip7z/7zip) | Not detected in repository metadata | Archive-format reference only; verify the official license before redistribution |
| [Apktool](https://github.com/iBotPeaches/Apktool) | Apache-2.0 | Optional APK inspection reference |
| [OmcTextDecoder](https://github.com/fei-ke/OmcTextDecoder) | Apache-2.0 | Samsung CSC format reference; not required by the P2 Plus workflow |
| [UY-Scuti](https://github.com/Kindness-Kismet/UY-Scuti) | Not detected | Reference inspection only; its binaries are not copied or relicensed here |
| [ImgKit-Scuti](https://github.com/Kindness-Kismet/ImgKit-Scuti) | Not detected | Source and behavior reference; its binaries are not bundled here |
| [billradar/android-lp-tools](https://github.com/billradar/android-lp-tools) | Not detected | Optional external advisory LP release; downloads are hash-checked and not bundled |
| [StevenBlack/hosts](https://github.com/StevenBlack/hosts) | MIT | Pinned `payload/hosts` text payload and `payload/hosts.LICENSE`; commit `8066d290cd6a2e677e9f1540dc717a7f66a8ddf0` |

## Bundled text payload

`payload/hosts` is copied from the pinned StevenBlack/hosts commit above. Its SHA-256 is `28f17709a4aaa2de035dc7f8e33d7bb504c32364ef599ce0d1d2c87174571c1a`. The complete MIT copyright and permission notice is retained in `payload/hosts.LICENSE`. This is a text data payload, not a third-party executable.

## Warranty and review material

Third-party software is provided by its respective authors **AS IS**, without warranty to the extent permitted by the applicable license. A warranty disclaimer is not a license grant.

Some review or explanatory text in this repository may be AI-assisted. It is informational, must be checked against the actual scripts and images, and does not change any third-party license obligations.

## License scope

This notice does not choose a license for the original code in this repository. In particular, a “free for non-commercial use” statement is not equivalent to GPL, MIT, or Apache licensing and must not be combined with those licenses as though they were interchangeable. Any license for the original code must be stated separately and deliberately.
