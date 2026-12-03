#!/usr/bin/env python3
"""Resolve managed build versions from the dependency registry and release metadata."""
import json
import os
from pathlib import Path
import re
import sys
import tomllib


def resolve(root, name, override):
    registry = tomllib.loads((root / ".github/dependency-scan.toml").read_text())
    versions = {}
    for dep in registry["dependencies"]:
        if not dep.get("version_file"):
            continue
        path = root / dep["version_file"]
        data = json.loads(path.read_text(encoding="utf-8"))
        version = data.get("version") if isinstance(data, dict) else None
        if not isinstance(version, str) or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version):
            raise ValueError(f"{path}: invalid release version")
        for variable in dep["version_variables"]:
            if not re.fullmatch(r"[A-Z][A-Z0-9_]*_VERSION", variable) or variable in versions:
                raise ValueError(f"Invalid or duplicate version variable: {variable}")
            versions[variable] = version
    if name in versions and override and override != versions[name]:
        raise ValueError(f"{name}: versionOverride does not match release.json")
    return versions


def main():
    try:
        versions = resolve(Path.cwd(), os.environ["BUILD_VERSION_NAME"], os.environ["BUILD_VERSION_OVERRIDE"])
        with open(os.environ["GITHUB_ENV"], "a", encoding="utf-8") as output:
            for name, version in versions.items():
                output.write(f"{name}={version}\n")
            output.write("MANAGED_VERSION_KEYS=" + " ".join(versions) + "\n")
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(f"Release version validation failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
