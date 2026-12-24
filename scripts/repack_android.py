#!/usr/bin/env python3
import argparse
import subprocess
import sys

from common import PlanError, read_text_file
from image_info import run_tool
from repack import Repack, tool_path


def has_config_entries(path):
    return any(
        line.strip() and not line.lstrip().startswith("#")
        for line in read_text_file(path).splitlines()
    )


class AndroidRepack(Repack):
    requires_compress_level_option = False

    def __init__(self, args):
        super().__init__(args)
        self.mkfs = str(tool_path(args.mkfs, "mkfs"))
        self.mkfs_help = run_tool([self.mkfs, "--help"])
        if "--file-contexts-file" in self.mkfs_help:
            self.file_contexts_option = "--file-contexts-file"
        elif "--file-contexts" in self.mkfs_help:
            self.file_contexts_option = "--file-contexts"
        else:
            self.file_contexts_option = None
        required = ["--fs-config-file", "--mount-point", "--mkfs-time"]
        missing = [option for option in required if option not in self.mkfs_help]
        if self.file_contexts_option is None:
            missing.append("--file-contexts")
        if missing:
            raise PlanError(
                "mkfs.erofs lacks required Android metadata options: "
                + ", ".join(missing)
                + "; select an Android WITH_ANDROID build and refuse to discard metadata inputs"
            )
        for item in self.partitions:
            for field in ("fs_config", "file_contexts"):
                if not has_config_entries(item[field]):
                    raise PlanError(f"{field} for {item['name']} has no entries; refusing to pack without explicit metadata")
        if self.compress is None:
            raise PlanError("erofs.compress must be explicitly selected for direct mkfs.erofs packing")
        if self.compress_level_option is not None:
            raise PlanError("erofs.compress_level_option is ImgKit-specific; use erofs.compress_level for mkfs.erofs")
        if self.extra_args:
            raise PlanError("erofs.extra_args is ImgKit-specific; direct mkfs.erofs arguments are not enabled")
        if self.manifest.get("erofs", {}).get("mkfs_extra_args", []):
            raise PlanError("erofs.mkfs_extra_args is disabled until kernel features and a no-change round trip are verified")

    def erofs_command(self, item, output):
        timestamp = item.get("timestamp")
        if timestamp is None:
            raise PlanError(f"partition {item['name']} requires an explicit timestamp")
        compression = self.compress
        if self.compress_level is not None:
            compression += f",{self.compress_level}"
        command = [
            self.mkfs,
            "-b", str(self.block_size),
            "-T", str(timestamp),
            "--mkfs-time",
            "-U", item["uuid"],
            f"--mount-point={item['mount']}",
            f"--fs-config-file={item['fs_config']}",
            f"{self.file_contexts_option}={item['file_contexts']}",
            "-z", compression,
        ]
        if "--preserve-mtime" in self.mkfs_help:
            command.append("--preserve-mtime")
        command += [str(output), str(item["tree"])]
        return command


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--mkfs", required=True)
    parser.add_argument("--img", required=True)
    parser.add_argument("--layout")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--replace", action="store_true")
    parser.add_argument("--roundtrip-verified", action="store_true")
    args = parser.parse_args()
    if args.replace and not args.apply:
        print("error: --replace requires --apply", file=sys.stderr)
        return 1
    if args.apply and not args.roundtrip_verified:
        print("error: --apply requires --roundtrip-verified after a real no-change EROFS/super round trip", file=sys.stderr)
        return 1
    try:
        plan = AndroidRepack(args)
        print(f"mkfs.erofs: {plan.mkfs}")
        print("Android fs_config and file_contexts inputs: required")
        print("Experimental mkfs arguments: disabled")
        plan.preflight()
        if args.apply:
            plan.apply()
        return 0
    except (PlanError, OSError, ValueError, TypeError, subprocess.SubprocessError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
