"""Resolve declared compatibility between Feedstock dependencies."""

from __future__ import annotations

import re
from dataclasses import dataclass

from dependency_scan import ScanError, parse_stable_version


@dataclass(frozen=True)
class VersionRange:
    minimum: str
    maximum_exclusive: str

    def contains(self, version: str) -> bool:
        candidate = parse_stable_version(version).key
        minimum = parse_stable_version(self.minimum).key
        maximum = parse_stable_version(
            self.maximum_exclusive
        ).key

        return minimum <= candidate < maximum


def parse_wsclean_everybeam_range(
    content: str,
) -> VersionRange:
    """Extract the supported EveryBeam range from WSClean CMake."""

    pattern = (
        r'find_package\(\s*EveryBeam\s+NO_MODULE\s+QUIET\s*\)'
        r'\s*if\(\s*\$\{EVERYBEAM_FOUND\}\s*\)'
        r'\s*if\(\s*\$\{EVERYBEAM_VERSION\}\s+'
        r'VERSION_LESS\s+"(\d+(?:\.\d+){1,3})"'
        r'\s+OR\s+\$\{EVERYBEAM_VERSION\}\s+'
        r'VERSION_GREATER_EQUAL\s+"(\d+(?:\.\d+){1,3})"'
        r'\s*\)\s*message\(\s*FATAL_ERROR\b'
    )

    matches = re.findall(pattern, content)

    if len(matches) != 1:
        raise ScanError(
            "Cannot determine WSClean EveryBeam compatibility"
        )

    minimum, maximum = matches[0]

    if (
        parse_stable_version(minimum).key
        >= parse_stable_version(maximum).key
    ):
        raise ScanError(
            "Invalid EveryBeam compatibility range"
        )

    return VersionRange(
        minimum=minimum,
        maximum_exclusive=maximum,
    )


def fetch_wsclean_cmake(version: str, http) -> str:
    """Retrieve CMakeLists.txt from a stable WSClean release."""

    from urllib.parse import quote

    if not re.fullmatch(r"\d+\.\d+\.0", version):
        raise ScanError(
            f"Unsupported WSClean release version: {version}"
        )

    tag = f"v{version[:-2]}"
    project = quote("aroffringa/wsclean", safe="")
    filename = quote("CMakeLists.txt", safe="")

    url = (
        f"https://gitlab.com/api/v4/projects/{project}"
        f"/repository/files/{filename}"
        f"?ref={quote(tag, safe='')}"
    )

    data = http.get_json(url)

    if (
        not isinstance(data, dict)
        or data.get("encoding") != "base64"
        or not isinstance(data.get("content"), str)
    ):
        raise ScanError(
            f"Invalid upstream CMake response for WSClean {version}"
        )

    import base64
    import binascii

    try:
        return base64.b64decode(
            "".join(data["content"].split()),
            validate=True,
        ).decode("utf-8")
    except (ValueError, UnicodeError, binascii.Error) as exc:
        raise ScanError(
            f"Cannot decode WSClean {version} CMakeLists.txt"
        ) from exc


def resolve_wsclean_version(
    dependency,
    current_version: str,
    everybeam_version: str,
    http,
    max_pages: int,
) -> str:
    """Select the smallest compatible stable WSClean release."""

    from dependency_scan import _gitlab_tag_candidates

    if (
        dependency.id != "wsclean"
        or dependency.source_type != "gitlab-tags"
        or dependency.base_url != "https://gitlab.com"
        or dependency.project != "aroffringa/wsclean"
    ):
        raise ScanError("Unexpected WSClean registry configuration")

    current = parse_stable_version(current_version)
    parse_stable_version(everybeam_version)

    # First check whether the current WSClean can be retained.
    supported = parse_wsclean_everybeam_range(
        fetch_wsclean_cmake(current_version, http)
    )

    if supported.contains(everybeam_version):
        return current_version

    # Discover available upstream releases.
    candidates = _gitlab_tag_candidates(
        dependency,
        http,
        max_pages,
    )

    ignored = {
        parse_stable_version(version).key
        for version in dependency.ignored_versions
    }

    newer = {}

    for candidate in candidates:
        try:
            version = parse_stable_version(candidate)
        except ScanError:
            continue

        if version.post is not None:
            continue

        if len(version.release) == 2:
            normalized = f"{version.text}.0"
        elif (
            len(version.release) == 3
            and version.release[2] == 0
        ):
            normalized = version.text
        else:
            continue

        if version.key <= current.key:
            continue

        if version.key in ignored:
            continue

        newer[version.key] = normalized

    # Check newer releases in ascending version order.
    for key in sorted(newer):
        candidate = newer[key]

        supported = parse_wsclean_everybeam_range(
            fetch_wsclean_cmake(candidate, http)
        )

        if supported.contains(everybeam_version):
            return candidate

    raise ScanError(
        f"No compatible newer WSClean release found "
        f"for EveryBeam {everybeam_version}"
    )
