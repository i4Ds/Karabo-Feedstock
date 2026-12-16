#!/usr/bin/env python3
"""Synchronize review-only upgrade candidate issues from the weekly scan issue.

Never builds, edits recipes, creates PRs, or publishes packages.
"""
from __future__ import annotations

import os
import re
from pathlib import Path
import argparse

from dependency_scan import (
    GitHubIssueClient, HttpClient, ScanError, load_registry, load_declared_versions,
    read_scan_state, validate_registry, TRACKING_MARKER,
)

from dependency_compatibility import resolve_wsclean_version

CANDIDATE_PREFIX = "<!-- karabo-upgrade-candidate:v1 "
VERSION_PREFIX = "<!-- karabo-upgrade-version:v1 "
DOWNSTREAM_PREFIX = "<!-- karabo-upgrade-downstream:v1 "
PENDING = "upgrade:pending"
APPROVED = "upgrade:approved"
DEFERRED = "upgrade:deferred"
LABELS = {PENDING: "d4c5f9", APPROVED: "0e8a16", DEFERRED: "cccccc"}


def marker(dependency_id: str) -> str:
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", dependency_id):
        raise ScanError("invalid dependency identifier")
    return f"{CANDIDATE_PREFIX}{dependency_id} -->"


def parse_candidate_metadata(body: str) -> tuple[str, str]:
    """Require exactly one valid dependency and version marker."""
    if not isinstance(body, str):
        raise ScanError("Invalid candidate issue body")

    dependency_matches = re.findall(
        r"<!-- karabo-upgrade-candidate:v1 ([a-z0-9][a-z0-9-]*) -->", body
    )
    version_matches = re.findall(
        r"<!-- karabo-upgrade-version:v1 ([0-9][0-9A-Za-z.+-]*) -->", body
    )
    if (
        len(re.findall(r"<!--\s*karabo-upgrade-candidate", body)) != 1
        or len(dependency_matches) != 1
    ):
        raise ScanError("Expected exactly one valid dependency marker")
    if (
        len(re.findall(r"<!--\s*karabo-upgrade-version", body)) != 1
        or len(version_matches) != 1
    ):
        raise ScanError("Expected exactly one valid candidate version marker")
    return dependency_matches[0], version_matches[0]


def parse_downstream_metadata(body: str) -> tuple[str, str] | None:
    """Read the explicitly resolved downstream target."""
    dependency, _ = parse_candidate_metadata(body)

    markers = re.findall(
        r"<!--\s*karabo-upgrade-downstream", body
    )

    matches = re.findall(
        r"<!-- karabo-upgrade-downstream:v1 "
        r"([a-z0-9][a-z0-9-]*) "
        r"([0-9]+\.[0-9]+\.[0-9]+) -->",
        body,
    )

    if not markers:
        return None

    if len(markers) != 1 or len(matches) != 1:
        raise ScanError(
            "Expected exactly one valid downstream marker"
        )

    downstream, version = matches[0]

    if dependency != "everybeam" or downstream != "wsclean":
        raise ScanError(
            "Unexpected coordinated dependency"
        )

    if not version.endswith(".0"):
        raise ScanError(
            "Unsupported WSClean release version"
        )

    return downstream, version


def issue_version(body: str) -> str:
    return parse_candidate_metadata(body)[1]


def resolve_candidate_downstream(
    registry, state: dict, dependency, latest: str
) -> tuple[str, str, str] | None:
    """Resolve the downstream version before requesting approval."""

    if dependency.id != "everybeam":
        return None

    if "wsclean" not in dependency.downstream:
        raise ScanError(
            "EveryBeam must declare WSClean as a downstream dependency"
        )

    matches = [
        dep for dep in registry.dependencies
        if dep.id == "wsclean"
    ]

    if len(matches) != 1:
        raise ScanError(
            "Expected exactly one WSClean registry entry"
        )

    current = (
        state["dependencies"]
        .get("wsclean", {})
        .get("configured", {})
        .get("WSCLEAN_VERSION")
    )

    if not isinstance(current, str) or not current:
        raise ScanError(
            "Missing configured WSClean version in scan state"
        )

    http = HttpClient(timeout=registry.settings.http_timeout_seconds)

    target = resolve_wsclean_version(
        matches[0],
        current,
        latest,
        http,
        registry.settings.max_pages,
    )

    return "wsclean", current, target


def candidate_body(
    dependency,
    current: str,
    latest: str,
    downstream: tuple[str, str, str] | None = None,
) -> str:
    coordinated = []

    if downstream is not None:
        dep_id, current_version, target_version = downstream

        coordinated = [
            f"{DOWNSTREAM_PREFIX}{dep_id} {target_version} -->",
            "",
            "### Coordinated compatibility plan",
            "",
            f"**Downstream dependency:** {dep_id}",
            f"**Current version:** `{current_version}`",
            f"**Compatible target:** `{target_version}`",
            "",
            (
                "The current downstream version can be retained."
                if current_version == target_version
                else "A coordinated downstream upgrade is required."
            ),
            "",
            "Approval authorizes both declared target versions.",
            "",
        ]

    return "\n".join([
        marker(dependency.id),
        f"{VERSION_PREFIX}{latest} -->",
        "## Dependency upgrade candidate", "",
        f"**Dependency:** {dependency.name} (`{dependency.id}`)",
        f"**Current:** `{current}`", f"**Candidate:** `{latest}`",
        f"**Upstream releases:** {dependency.release_page}",
        f"**Relevant recipes:** {', '.join(f'`{p}`' for p in dependency.recipes) or 'shared build configuration'}", "",
        *coordinated,
        "### Review before approval", "",
        "- [ ] Confirm Karabo-Pipeline or a Feedstock consumer still needs this dependency",
        "- [ ] Check Python 3.12 and NumPy 2.x compatibility (including compiled ABI)",
        "- [ ] Review AMD64/ARM64, CUDA/MPI and coupled dependencies where applicable",
        "- [ ] Check upstream release notes and existing patches", "",
        "### Decision", "",
        f"Apply `{APPROVED}` to authorize *preparation* of this upgrade, or `{DEFERRED}` to postpone it.",
        "Approval triggers automated verification and, if successful, preparation of a Draft PR.",
        "The Draft PR undergoes centralized CI validation and requires manual review and merge. After merge to main, selected managed releases are automatically built, validated and published to Anaconda.",
        "", f"**Registry notes:** {dependency.notes or 'None'}", "",
    ])



def all_candidate_issues(
    client: GitHubIssueClient,
    *,
    fresh: bool = False,
) -> dict[str, dict]:
    """Select one candidate per dependency, preserving historical issues."""
    open_candidates = {}
    closed_candidates = {}
    page = 1

    while True:
        issues = client._request(
            "GET",
            f"/issues?state=all&per_page=100&page={page}",
        )

        if not isinstance(issues, list):
            raise ScanError("GitHub issues API did not return a list")

        for issue in issues:
            if "pull_request" in issue:
                continue

            body = issue.get("body") or ""
            if (
                not re.search(r"<!--\s*karabo-upgrade-(?:candidate|version)", body)
            ):
                continue

            dep_id, _ = parse_candidate_metadata(body)
            creator = (issue.get("user") or {}).get("login", "")

            if creator != "github-actions[bot]":
                raise ScanError(
                    f"Untrusted candidate issue for {dep_id}"
                )

            if issue.get("state") == "open":
                if dep_id in open_candidates:
                    raise ScanError(
                        f"duplicate open candidate issues found for {dep_id}"
                    )
                open_candidates[dep_id] = issue

            elif issue.get("state") == "closed":
                # GitHub issue numbers increase over time.
                previous = closed_candidates.get(dep_id)
                if (
                    previous is None
                    or issue["number"] > previous["number"]
                ):
                    closed_candidates[dep_id] = issue
            else:
                raise ScanError(
                    f"Unexpected issue state for {dep_id}"
                )

        if len(issues) < 100:
            break

        page += 1

    if fresh:
        return open_candidates

    return {**closed_candidates, **open_candidates}


def synchronize(
    client: GitHubIssueClient,
    registry,
    state: dict,
    *,
    fresh: bool = False,
) -> list[str]:
    """Synchronize dependency upgrade candidates safely.

    Normal scan:
      - Preserve closed candidates for the same version.
      - Create a new issue when a newer candidate version appears.
      - Reuse existing open candidates.

    Fresh scan:
      - Ignore closed historical candidates.
      - Create new issues when no open candidate exists.
      - Never duplicate existing open candidates.

    Neither mode automatically approves upgrades or publishes packages.
    """
    deps = {dep.id: dep for dep in registry.dependencies}
    existing = all_candidate_issues(client, fresh=fresh)
    changes = []

    for dep_id, entry in state["dependencies"].items():

        # Only process dependencies with available updates.
        if entry["status"] != "update" or dep_id not in deps:
            continue

        dep = deps[dep_id]

        # Skip retired or manually managed dependencies.
        if dep.source_type in {"retired", "manual"}:
            continue

        latest = entry["latest"]
        if not latest:
            continue

        current = ", ".join(
            f"{key}={value}"
            for key, value in entry["configured"].items()
        )

        downstream = resolve_candidate_downstream(
            registry, state, dep, latest
        )

        body = candidate_body(
            dep, current, latest, downstream
        )

        expected_downstream = (
            (downstream[0], downstream[2])
            if downstream is not None
            else None
        )
        title = (
            f"[Upgrade candidate] {dep.name}: "
            f"{current} → {latest}"
        )

        found = existing.get(dep_id)

        # Closed issues are historical records.
        # Preserve a closed issue if the candidate version is unchanged.
        # Create a new issue if a different version is detected.
        if (
            found is not None
            and found["state"] == "closed"
            and (
                issue_version(found.get("body") or "") != latest
                or parse_downstream_metadata(
                    found.get("body") or ""
                ) != expected_downstream
            )
        ):
            found = None

        # Create a new candidate if no applicable issue exists.
        if found is None:
            result = client._request(
                "POST",
                "/issues",
                {
                    "title": title,
                    "body": body,
                    "labels": [PENDING],
                },
            )

            changes.append(
                f"Created candidate #{result['number']}: {dep_id}"
            )
            continue

        existing_version = issue_version(
            found.get("body") or ""
        )

        # Preserve an existing candidate when its version matches.
        # This also preserves manual closure and approval decisions.
        existing_downstream = parse_downstream_metadata(
            found.get("body") or ""
        )

        if (
            existing_version == latest
            and existing_downstream == expected_downstream
        ):
            continue

        # An open candidate exists, but its version has changed.
        # Update it and require a new approval.
        number = found["number"]

        labels = [
            label["name"]
            for label in found.get("labels", [])
            if label["name"] not in {
                PENDING,
                APPROVED,
                DEFERRED,
            }
        ]
        labels.append(PENDING)

        client._request(
            "PATCH",
            f"/issues/{number}",
            {
                "title": title,
                "body": body,
                "labels": labels,
                "state": "open",
            },
        )

        changes.append(
            f"Updated candidate #{number} for {dep_id} to {latest}"
        )

    return changes


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Synchronize dependency upgrade candidate issues."
    )
    parser.add_argument(
        "--fresh",
        action="store_true",
        help="Create new candidates while preserving closed historical issues.",
    )
    args = parser.parse_args()

    root = Path(__file__).resolve().parents[2]
    registry = load_registry(root / ".github/dependency-scan.toml")
    build_versions = load_declared_versions(registry, root)
    validate_registry(registry, build_versions, root)

    repo = os.environ.get("GITHUB_REPOSITORY", "")
    if repo != registry.settings.expected_repository:
        raise ScanError(
            "candidate sync requires the expected upstream repository"
        )

    token = os.environ.get("GITHUB_TOKEN")
    if not token:
        raise ScanError("GITHUB_TOKEN is required")
    client = GitHubIssueClient(repo, token, 20)
    tracking = client.find_open_issue(TRACKING_MARKER)
    if tracking is None:
        print("No open dependency tracking issue; no candidates to synchronize")
        return
    state = read_scan_state(tracking.get("body") or "")
    if state is None:
        raise ScanError(
            "tracking issue has no valid structured scan state"
        )

    for name, color in LABELS.items():
        try:
            client._request(
                "POST",
                "/labels",
                {"name": name, "color": color},
            )
        except Exception as exc:
            if getattr(exc, "status", None) != 422:
                raise

    for line in synchronize(
        client,
        registry,
        state,
        fresh=args.fresh,
    ):
        print(line)


if __name__ == "__main__":
    main()
