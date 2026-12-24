#!/usr/bin/env python3
import argparse
import json
import os
import sys
from pathlib import Path

from common import PlanError, absolute, read_text_file, require_regular_file, resolve_under, write_text_atomic
from content_inventory import parse_init
from layout import parse_layout


def collect_services(work_root, layout_value=None):
    layout = parse_layout(work_root, layout_value)
    services = {}
    owners = {}
    for partition in layout.partitions:
        root = resolve_under(layout.work_root, partition.tree)
        for directory, dirnames, filenames in os.walk(root, topdown=True, followlinks=False):
            current = Path(directory)
            real_directories = []
            for name in sorted(dirnames):
                path = current / name
                if path.is_symlink():
                    continue
                real_directories.append(name)
            dirnames[:] = real_directories
            for name in sorted(filenames):
                if not name.endswith(".rc"):
                    continue
                path = current / name
                if path.is_symlink():
                    raise PlanError(f"symlink init file is refused: {path}")
                require_regular_file(path)
                text = read_text_file(path)
                for service in parse_init(text)["services"]:
                    android_path = layout.android_path(path)
                    previous = owners.get(android_path)
                    if previous is not None and previous != path:
                        raise PlanError(
                            f"ambiguous init path {android_path}: {previous} and {path}"
                        )
                    owners[android_path] = path
                    services.setdefault(service["name"], set()).add(android_path)
    return {
        "layout": layout.kind,
        "services": [
            {"name": name, "files": sorted(services[name])}
            for name in sorted(services)
        ],
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--work-root", required=True)
    parser.add_argument("--layout", help="layout JSON file, or auto/flat/nested/sar")
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    try:
        report = collect_services(absolute(args.work_root), args.layout)
        write_text_atomic(args.output, json.dumps(report, indent=2, sort_keys=True) + "\n")
        print(f"wrote {len(report['services'])} services to {args.output}")
        return 0
    except (PlanError, OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
