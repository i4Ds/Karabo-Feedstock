#!/usr/bin/env python3
"""Determine package publication targets from release metadata."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import urlopen



REPO_ROOT = Path(__file__).resolve().parents[2]

# Managed release metadata and corresponding Conda packages.
PUBLICATION_TARGETS = {
    "aotools": ("aotools",),
    "tools21cm": ("tools21cm",),
    "idg": ("idg",),
    "everybeam": ("everybeam",),
    "wsclean": ("wsclean",),
    "oskar": ("oskar", "oskarpy"),
    "finufft": ("finufft",),
    "pybdsf": ("bdsf",),
    "ska-telmodel": ("ska-telmodel",),
    "ska-sdp-datamodels": ("ska-sdp-datamodels",),
    "ska-sdp-func": ("ska-sdp-func",),
    "ska-sdp-func-python": ("ska-sdp-func-python",),
    "eidos": ("eidos",),
    "seqfile": ("seqfile",),
}


@dataclass(frozen=True)
class Release:
    version: str
    build_number: int

    @property
    def identity(self):
        return (
            tuple(map(int, self.version.split("."))),
            self.build_number,
        )


def parse_release(content: str) -> Release:
    """Validate and return a package release identity."""
    data = json.loads(content)

    if not isinstance(data, dict):
        raise ValueError("Release metadata must be an object")

    version = data.get("version")
    build_number = data.get("build_number")

    if not isinstance(version, str) or not re.fullmatch(
        r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)",
        version,
    ):
        raise ValueError("Invalid release version")

    if type(build_number) is not int or build_number < 0:
        raise ValueError("Invalid release build number")

    return Release(version, build_number)


def release_at_revision(root, revision, dependency):
    """Read release metadata from an exact Git revision."""
    path = f"{dependency}/release.json"

    content = subprocess.check_output(
        ["git", "show", f"{revision}:{path}"],
        cwd=root,
        text=True,
    )

    return parse_release(content)


def publication_plan(root, base, head):
    """Select packages with a newer release identity."""
    result = {}

    for dependency, packages in PUBLICATION_TARGETS.items():
        before = release_at_revision(root, base, dependency)
        after = release_at_revision(root, head, dependency)

        if after.identity < before.identity:
            raise ValueError(
                f"Release downgrade detected: {dependency}"
            )

        if after.identity == before.identity:
            continue

        for package in packages:
            result[package] = {
                "dependency": dependency,
                "version": after.version,
                "build_number": after.build_number,
            }

    return result



# Expected architectures for the existing build workflows.
AMD64 = ("linux-64",)
NATIVE = ("linux-64", "linux-aarch64")
NOARCH = ("noarch",)

PACKAGE_PLATFORMS = {
    "aotools": AMD64,
    "tools21cm": NATIVE,
    "idg": AMD64,
    "everybeam": NATIVE,
    "wsclean": NATIVE,
    "oskar": NATIVE,
    "oskarpy": NATIVE,
    "finufft": AMD64,
    "bdsf": NATIVE,
    "ska-telmodel": NOARCH,
    "ska-sdp-datamodels": NOARCH,
    "ska-sdp-func": NATIVE,
    "ska-sdp-func-python": NOARCH,
    "eidos": NOARCH,
    "seqfile": AMD64,
}


def expected_variants(package):
    """Return expected platform and variant combinations."""
    platforms = PACKAGE_PLATFORMS[package]

    if package == "idg":
        variants = ("nompi", "mpich", "openmpi")
    elif package == "oskar" or platforms == NOARCH:
        variants = ("default",)
    else:
        variants = ("py312",)

    return {
        (platform, variant)
        for platform in platforms
        for variant in variants
    }


def expected_build_number(package, variant, build_number):
    """Return the actual Conda build number for a release variant."""
    if package == "idg" and variant == "nompi":
        return build_number + 100

    return build_number


def build_variant(package, build_string, build_number):
    """Identify a supported Conda build variant."""
    suffix = f"_{build_number}"

    if not build_string.endswith(suffix):
        raise ValueError("Build string and build number disagree")

    if PACKAGE_PLATFORMS[package] == NOARCH:
        return "default"

    if package == "oskar":
        if re.fullmatch(r"h[a-zA-Z0-9]+_[0-9]+", build_string):
            return "default"

        # Historical OSKAR packages did not include a hash.
        if re.fullmatch(r"_[0-9]+", build_string):
            return "legacy"

    elif package == "idg":
        match = re.fullmatch(
            r"(nompi|mpi_mpich|mpi_openmpi|mpich|openmpi)"
            r"_h[a-zA-Z0-9]+_[0-9]+",
            build_string,
        )
        if match:
            return match[1].removeprefix("mpi_")

    else:
        match = re.fullmatch(
            r"(py[0-9]+)h[a-zA-Z0-9]+_[0-9]+",
            build_string,
        )
        if match:
            return match[1]

        # Historical Seqfile packages used hashless build strings.
        if package == "seqfile":
            match = re.fullmatch(
                r"(py[0-9]+)_[0-9]+",
                build_string,
            )
            if match:
                return match[1]

    raise ValueError(
        f"Unrecognized build string for {package}: {build_string}"
    )


def publication_state(package, files, version, build_number):
    """Classify publication completeness for one package."""
    expected = expected_variants(package)
    found = set()

    expected_numbers = {
        expected_build_number(package, variant, build_number)
        for _, variant in expected
    }

    if not isinstance(files, list):
        raise ValueError("Invalid Anaconda files response")

    for item in files:
        if not isinstance(item, dict):
            raise ValueError("Invalid Anaconda package record")

        if item.get("version") != version:
            continue

        attrs = item.get("attrs")
        labels = item.get("labels")

        if not isinstance(attrs, dict):
            raise ValueError("Invalid Anaconda package attributes")

        if not isinstance(labels, list):
            raise ValueError("Invalid Anaconda package labels")

        number = attrs.get("build_number")
        if type(number) is not int or number < 0:
            raise ValueError("Invalid Anaconda build number")

        if number not in expected_numbers or "main" not in labels:
            continue

        basename = item.get("basename")
        build_string = attrs.get("build")

        if not isinstance(basename, str):
            raise ValueError("Invalid Anaconda package basename")

        if not isinstance(build_string, str):
            raise ValueError("Invalid Anaconda build string")

        platform, separator, filename = basename.partition("/")

        if not separator or not filename:
            raise ValueError("Invalid Anaconda package path")

        if platform not in PACKAGE_PLATFORMS[package]:
            continue

        variant = build_variant(
            package, build_string, number
        )

        if number != expected_build_number(
            package, variant, build_number
        ):
            continue

        # Ignore historical Python variants outside our matrix.
        if re.fullmatch(r"py[0-9]+", variant) and variant != "py312":
            continue

        # Legacy OSKAR builds do not satisfy current completeness.
        if package == "oskar" and variant == "legacy":
            continue

        identity = (platform, variant)

        if identity not in expected:
            raise ValueError(
                f"Unexpected publication variant: {package}: {identity}"
            )

        found.add(identity)

    if not found:
        return "missing"

    if found == expected:
        return "complete"

    raise ValueError(
        f"Partial publication for {package}: "
        f"found={sorted(found)}, "
        f"missing={sorted(expected - found)}"
    )


def fetch_package_files(package):
    """Read package records from the public i4ds channel."""
    if package not in PACKAGE_PLATFORMS:
        raise ValueError(f"Unsupported publication package: {package}")

    url = f"https://api.anaconda.org/package/i4ds/{package}"

    try:
        with urlopen(url, timeout=30) as response:
            data = json.load(response)
    except HTTPError as error:
        if error.code == 404:
            return []
        raise

    if not isinstance(data, dict):
        raise ValueError("Invalid Anaconda API response")

    files = data.get("files")

    if not isinstance(files, list):
        raise ValueError("Invalid Anaconda files response")

    return files


def reject_outdated_publication(package, files, version, build_number):
    """Reject releases older than relevant packages on Anaconda main."""
    requested = parse_release(json.dumps({
        "version": version,
        "build_number": build_number,
    }))

    expected = expected_variants(package)

    if not isinstance(files, list):
        raise ValueError("Invalid Anaconda files response")

    for item in files:
        if not isinstance(item, dict):
            raise ValueError("Invalid Anaconda package record")

        labels = item.get("labels")

        if not isinstance(labels, list):
            raise ValueError("Invalid Anaconda package labels")

        if "main" not in labels:
            continue

        basename = item.get("basename")

        if not isinstance(basename, str):
            raise ValueError("Invalid Anaconda package basename")

        platform, separator, filename = basename.partition("/")

        if not separator or not filename:
            raise ValueError("Invalid Anaconda package path")

        if platform not in PACKAGE_PLATFORMS[package]:
            continue

        attrs = item.get("attrs")

        if not isinstance(attrs, dict):
            raise ValueError("Invalid Anaconda package attributes")

        existing = parse_release(json.dumps({
            "version": item.get("version"),
            "build_number": attrs.get("build_number"),
        }))

        if existing.identity[0] < requested.identity[0]:
            continue

        build_string = attrs.get("build")

        if not isinstance(build_string, str):
            raise ValueError("Invalid Anaconda build string")

        variant = build_variant(
            package, build_string, existing.build_number
        )

        # Legacy OSKAR builds may still be selected by Conda.
        if package == "oskar" and variant == "legacy":
            variant = "default"

        if (platform, variant) not in expected:
            continue

        expected_number = expected_build_number(
            package, variant, build_number
        )

        if (
            existing.identity[0] > requested.identity[0]
            or (
                existing.identity[0] == requested.identity[0]
                and existing.build_number > expected_number
            )
        ):
            raise ValueError(
                f"Outdated publication for {package}: "
                f"{platform}/{variant} already has "
                f"{existing.version} build {existing.build_number}; "
                f"requested {version} build {expected_number}"
            )


def check_publication(package, version, build_number):
    """Check the current publication state without modifying Anaconda."""
    files = fetch_package_files(package)

    reject_outdated_publication(
        package, files, version, build_number
    )

    return publication_state(
        package, files, version, build_number
    )


def filter_publication_targets(targets):
    """Keep only selected releases missing from Anaconda main."""
    result = {}

    for package, target in targets.items():
        state = check_publication(
            package,
            target["version"],
            target["build_number"],
        )

        if state == "complete":
            continue

        if state != "missing":
            raise ValueError(
                f"Unexpected publication state for {package}: {state}"
            )

        result[package] = target

    return result


# Managed upstream packages required by downstream publication.
# FFTW is external and is resolved by Conda.
PUBLICATION_UPSTREAMS = {
    "oskarpy": ("oskar",),
    "wsclean": ("everybeam",),
    "ska-sdp-datamodels": ("ska-telmodel",),
    "ska-sdp-func-python": (
        "ska-sdp-datamodels",
        "ska-sdp-func",
        "ska-telmodel",
    ),
}


def validate_upstream_availability(root, head, targets):
    """Require managed upstream releases to be available or selected."""
    owners = {
        package: dependency
        for dependency, packages in PUBLICATION_TARGETS.items()
        for package in packages
    }

    checked = set()

    for package in targets:
        for upstream in PUBLICATION_UPSTREAMS.get(package, ()):
            # Selected upstreams are handled by workflow job ordering.
            if upstream in targets or upstream in checked:
                continue

            release = release_at_revision(
                root, head, owners[upstream]
            )

            state = publication_state(
                upstream,
                fetch_package_files(upstream),
                release.version,
                release.build_number,
            )

            if state != "complete":
                raise ValueError(
                    f"Unavailable upstream for {package}: "
                    f"{upstream} {release.version} "
                    f"build {release.build_number}: {state}"
                )

            checked.add(upstream)


def verify_publication_targets(targets):
    """Verify that every selected release is complete on Anaconda main."""
    if not isinstance(targets, dict):
        raise ValueError("Invalid publication targets")

    failures = []

    for package, target in sorted(targets.items()):
        try:
            if package not in PACKAGE_PLATFORMS:
                raise ValueError(
                    f"Unsupported publication package: {package}"
                )

            release = parse_release(json.dumps(target))

            state = publication_state(
                package,
                fetch_package_files(package),
                release.version,
                release.build_number,
            )

            if state != "complete":
                raise ValueError(
                    f"{release.version} build "
                    f"{release.build_number}: {state}"
                )

            print(
                f"Verified publication: {package} "
                f"{release.version} build "
                f"{release.build_number}"
            )

        except (ValueError, OSError) as error:
            failures.append(f"{package}: {error}")

    if failures:
        raise ValueError(
            "Publication verification failed:\\n"
            + "\\n".join(failures)
        )


def main():
    parser = argparse.ArgumentParser(
        description="Plan package publication."
    )
    parser.add_argument("--base", required=True)
    parser.add_argument("--head", default="HEAD")
    parser.add_argument(
        "--check-channel",
        action="store_true",
        help="Exclude releases already complete on Anaconda main.",
    )
    args = parser.parse_args()

    result = publication_plan(
        REPO_ROOT, args.base, args.head
    )

    if args.check_channel:
        result = filter_publication_targets(result)
        validate_upstream_availability(
            REPO_ROOT, args.head, result
        )

    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
