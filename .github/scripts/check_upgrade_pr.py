"""Read-only conflict guard for automated dependency upgrade PRs."""
from __future__ import annotations

import argparse
import os
import re
from urllib.parse import quote

from dependency_scan import GitHubApiError, GitHubIssueClient, ScanError


# Dependencies that must not be upgraded concurrently.
UPGRADE_CONFLICT_GROUPS = (
    frozenset({"everybeam", "wsclean"}),
)


def conflicting_dependencies(dependency: str) -> frozenset[str]:
    """Return dependencies sharing an upgrade conflict group."""
    conflicts = {dependency}

    for group in UPGRADE_CONFLICT_GROUPS:
        if dependency in group:
            conflicts.update(group)

    return frozenset(conflicts)


def check_upgrade_pr(client, dependency: str, version: str, issue: int) -> str:
    """Return create or skip; reject conflicting automation work."""
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", dependency):
        raise ScanError("Invalid dependency")
    if not re.fullmatch(r"[0-9][0-9A-Za-z.+-]*", version) or issue <= 0:
        raise ScanError("Invalid candidate version or issue")
    target = f"automation/{dependency}-{version}-issue-{issue}"
    dependencies = "|".join(
        re.escape(name)
        for name in sorted(conflicting_dependencies(dependency))
    )
    pattern = re.compile(
        rf"automation/(?:{dependencies})-[0-9][0-9A-Za-z.+-]*-issue-[0-9]+"
    )
    matches = []
    for page in range(1, 101):
        pulls = client._request("GET", f"/pulls?state=open&per_page=100&page={page}")
        if not isinstance(pulls, list):
            raise ScanError("Invalid pull request response")
        for pr in pulls:
            if not isinstance(pr, dict) or not isinstance(pr.get("head"), dict):
                raise ScanError("Invalid pull request metadata")
            head = pr["head"]
            ref = head.get("ref")
            if not isinstance(ref, str):
                raise ScanError("Invalid pull request head")
            if not pattern.fullmatch(ref):
                continue
            repo = head.get("repo") or {}
            base = pr.get("base") or {}
            if (ref != target or repo.get("full_name") != client.repository
                    or base.get("ref") != "main"):
                raise ScanError(f"Conflicting upgrade PR: {ref}")
            matches.append(pr)
        if len(pulls) < 100:
            break
    else:
        raise ScanError("Pull request pagination limit reached")
    if len(matches) > 1:
        raise ScanError("Multiple matching upgrade PRs")
    if matches:
        return "skip"
    try:
        client._request("GET", f"/git/ref/heads/{quote(target, safe='/')}")
    except GitHubApiError as error:
        if error.status != 404:
            raise
        return "create"
    raise ScanError(f"Existing automation branch must be preserved: {target}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dependency", required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--issue", required=True, type=int)
    args = parser.parse_args()
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    if repo != "i4Ds/Karabo-Feedstock":
        raise ScanError("Wrong repository")
    client = GitHubIssueClient(repo, os.environ.get("GITHUB_TOKEN", ""), 20)
    decision = check_upgrade_pr(client, args.dependency, args.version, args.issue)
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
        output.write(f"decision={decision}\n")
    print(f"Upgrade PR decision: {decision}")


if __name__ == "__main__":
    main()
