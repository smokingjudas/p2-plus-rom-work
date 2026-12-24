#!/usr/bin/env python3
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import zipfile
from common import PlanError, absolute, require_directory, require_executable, require_regular_file, sha256_file, write_text_atomic


BACKGROUND_NETWORK_PERMISSIONS = {
    "android.permission.INTERNET",
    "android.permission.ACCESS_NETWORK_STATE",
    "android.permission.FOREGROUND_SERVICE",
    "android.permission.FOREGROUND_SERVICE_DATA_SYNC",
    "android.permission.RECEIVE_BOOT_COMPLETED",
    "android.permission.WAKE_LOCK",
}
ANY_NETWORK_PERMISSIONS = {
    "android.permission.INTERNET",
    "android.permission.ACCESS_NETWORK_STATE",
    "android.permission.ACCESS_WIFI_STATE",
    "android.permission.CHANGE_NETWORK_STATE",
    "android.permission.CHANGE_WIFI_STATE",
    "android.permission.ACCESS_LOCAL_NETWORK",
}
TELEMETRY_PERMISSIONS = {
    "android.permission.QUERY_ALL_PACKAGES",
    "android.permission.REQUEST_INSTALL_PACKAGES",
    "android.permission.READ_EXTERNAL_STORAGE",
    "android.permission.WRITE_EXTERNAL_STORAGE",
    "android.permission.MANAGE_EXTERNAL_STORAGE",
    "android.permission.READ_MEDIA_IMAGES",
    "android.permission.READ_MEDIA_VIDEO",
    "android.permission.READ_MEDIA_AUDIO",
    "android.permission.ACCESS_MEDIA_LOCATION",
    "android.permission.GET_ACCOUNTS",
    "android.permission.READ_PHONE_STATE",
}


def classify_permissions(permissions):
    declared = set(permissions)
    return {
        "background_network": sorted(declared & BACKGROUND_NETWORK_PERMISSIONS),
        "any_network": sorted(declared & ANY_NETWORK_PERMISSIONS),
        "telemetry_suspect": sorted(declared & TELEMETRY_PERMISSIONS),
    }


def resolve_tool(value, field):
    if not isinstance(value, str) or not value:
        raise PlanError(f"{field} must be a non-empty string")
    if value.startswith("/"):
        path = absolute(value)
    else:
        resolved = shutil.which(value)
        if resolved is None:
            raise PlanError(f"{field} was not found on PATH: {value}")
        path = absolute(resolved)
    return require_executable(path)


def run_tool(command, timeout=30, allow_failure=False):
    try:
        result = subprocess.run(
            [str(part) for part in command],
            capture_output=True,
            text=True,
            check=False,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        raise PlanError(f"tool timed out: {command[0]}") from exc
    except OSError as exc:
        raise PlanError(f"cannot run {command[0]}: {exc}") from exc
    if result.returncode != 0 and not allow_failure:
        raise PlanError(f"tool failed ({result.returncode}): {command[0]}: {result.stderr.strip()}")
    return result


def parse_badging(output):
    patterns = {
        "package_name": r"(?m)^package: name='([^']+)'",
        "version_code": r"(?m)^package:.*\bversionCode='([^']*)'",
        "version_name": r"(?m)^package:.*\bversionName='([^']*)'",
        "platform_build_version_name": r"(?m)^package:.*\bplatformBuildVersionName='([^']*)'",
        "application_label": r"(?m)^application-label:'([^']*)'",
        "launchable_activity": r"(?m)^launchable-activity: name='([^']+)'",
        "native_code": r"(?m)^native-code: '([^']*)'",
    }
    result = {}
    for key, pattern in patterns.items():
        match = re.search(pattern, output)
        if match:
            result[key] = match.group(1)
    return result


def parse_permissions(output):
    return [line.strip() for line in output.splitlines() if line.strip() and not line.lstrip().startswith("#")]


def audit_zip(path):
    with zipfile.ZipFile(path) as archive:
        infos = archive.infolist()
        bad_file = archive.testzip()
        if bad_file:
            raise PlanError(f"ZIP CRC failure in {path}: {bad_file}")
        names = [info.filename for info in infos]
        native_abis = sorted({
            parts[1]
            for entry in names
            if len(parts := entry.split("/")) >= 3 and parts[0] == "lib" and parts[2]
        })
        return {
            "file_count": len(infos),
            "uncompressed_size": sum(info.file_size for info in infos),
            "compressed_size": sum(info.compress_size for info in infos),
            "dex_files": sorted(entry for entry in names if entry.endswith(".dex")),
            "native_abis": native_abis,
            "native_libraries": sorted(entry for entry in names if entry.startswith("lib/") and not entry.endswith("/")),
            "signature_entries": sorted(entry for entry in names if entry.upper().startswith("META-INF/") and entry.upper().endswith((".RSA", ".DSA", ".EC", ".SF", ".MF"))),
            "has_resources_arsc": "resources.arsc" in names,
        }


def audit_apk(path, aapt=None, apksigner=None):
    path = require_regular_file(path)
    result = {"path": str(path), "size": path.stat().st_size, "sha256": sha256_file(path)}
    try:
        result["zip"] = audit_zip(path)
    except (OSError, zipfile.BadZipFile, RuntimeError, PlanError) as exc:
        result["error"] = f"ZIP inspection failed: {exc}"
    if aapt is not None:
        try:
            badging = run_tool([aapt, "dump", "badging", path])
            result["badging"] = parse_badging(badging.stdout)
            permissions = run_tool([aapt, "dump", "permissions", path])
            result["permissions"] = parse_permissions(permissions.stdout)
            result["permission_classes"] = classify_permissions(result["permissions"])
        except PlanError as exc:
            result["error"] = f"aapt inspection failed: {exc}"
    else:
        result["badging"] = {"status": "not_requested"}
        result["permission_classes"] = {"status": "not_requested"}
    if apksigner is not None:
        try:
            signature = run_tool([apksigner, "verify", "--print-certs", path], allow_failure=True)
            result["signature"] = {
                "verified": signature.returncode == 0,
                "returncode": signature.returncode,
                "output": signature.stdout,
                "error": signature.stderr,
            }
        except PlanError as exc:
            result["error"] = f"apksigner inspection failed: {exc}"
    else:
        result["signature"] = {"status": "not_requested"}
    return result


def apk_files(root):
    result = []
    for directory, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = sorted(name for name in dirnames if not os.path.islink(os.path.join(directory, name)))
        for filename in sorted(filenames):
            if not filename.lower().endswith(".apk"):
                continue
            path = os.path.join(directory, filename)
            if os.path.islink(path):
                raise PlanError(f"symlink APK is refused: {path}")
            result.append(path)
    return sorted(result)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("root")
    parser.add_argument("--aapt")
    parser.add_argument("--apksigner")
    parser.add_argument("--output")
    args = parser.parse_args()
    try:
        root = require_directory(absolute(args.root))
        aapt = resolve_tool(args.aapt, "aapt") if args.aapt else None
        apksigner = resolve_tool(args.apksigner, "apksigner") if args.apksigner else None
        paths = apk_files(root)
        if not paths:
            raise PlanError(f"no APK files found under {root}")
        results = []
        for path in paths:
            try:
                results.append(audit_apk(path, aapt, apksigner))
            except (PlanError, OSError, ValueError, TypeError) as exc:
                results.append({"path": path, "error": str(exc)})
        error_count = sum(1 for result in results if "error" in result)
        report = {"apk_count": len(results), "error_count": error_count, "apks": results}
        rendered = json.dumps(report, indent=2, sort_keys=True) + "\n"
        if args.output:
            write_text_atomic(absolute(args.output), rendered, allow_unsupported_xattrs=True)
        else:
            print(rendered, end="")
        return 1 if error_count else 0
    except (PlanError, OSError, ValueError, TypeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
