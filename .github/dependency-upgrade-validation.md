# Dependency upgrade validation and publication

## Automated upgrade lifecycle

1. The weekly dependency scanner detects upstream releases and creates
   candidate issues.
2. A maintainer reviews the candidate and applies the approval label.
3. Automated verification and upgrade preparation create a Draft PR.
4. Centralized CI validates the affected dependency and its downstream
   consumers without publishing packages.
5. A maintainer reviews and merges the PR.
6. Selected managed releases are automatically built, validated and
   published to the i4ds Anaconda channel.

Approval authorizes upgrade preparation, not publication.
Merging to main is the publication decision.

## Pull request validation

The centralized workflow `validate_dependency_pr.yml` detects affected
dependencies and runs their existing reusable build workflows with
`publish: false`.

Conda builds use `--no-anaconda-upload`. Built packages are retained as
GitHub artifacts for seven days and tested through a local Conda channel.

Where required, downstream validation consumes the newly built upstream
artifacts rather than silently testing older remote packages.

PR validation does not receive publishing credentials.

## Automatic publication after merge

The centralized workflow `publish_dependencies_main.yml` runs on pushes
to main in the i4Ds/Karabo-Feedstock repository.

The publication planner compares managed release metadata before and
after the push. Only changed release identities are selected.

For example, an EveryBeam upgrade publishes EveryBeam only. WSClean is
validated during PR CI but is not published unless its own release
identity changes.

OSKAR and OSKARPY share a managed release. FFTW upgrades increment the
FINUFFT build number because FFTW is an external dependency.

Documentation-only changes and unchanged release identities do not
trigger package builds or publication.

## Release metadata

For managed packages, update the corresponding release.json:

- Use build number 0 for a new upstream version.
- Increment the build number for a rebuild of the same version.
- Preserve package-specific build conventions, including IDG variants.
- Keep coupled dependency versions consistent.

The release metadata is the source of truth for publication selection.

## Publication safeguards

Before publication, the workflow:

- Runs maintenance unit tests.
- Rejects release downgrades and outdated publication targets.
- Checks existing packages on the i4ds main label.
- Skips releases that are already complete.
- Rejects partial releases and unexpected API errors.
- Checks required managed upstream releases.
- Requires the Anaconda publishing token.
- Validates selected packages without publishing.

Selected packages are then rebuilt and published through their existing
reusable build workflows.

Upstream packages must succeed before selected downstream packages
can proceed.

The publication workflow is serialized and does not cancel running
publication jobs. Do not run manual publication concurrently.

After publication, the workflow verifies the expected package versions,
build numbers, architectures and variants on Anaconda.

## Publication destination

Packages are published to the i4ds channel with the main label:

https://anaconda.org/i4ds/dashboard

The workflow uses ANACONDA_SECRET and requires the i4ds channel.
No force or overwrite flag is used.

## Operational limitations

Publication rebuilds the merged code rather than promoting the exact
PR validation artifact.

A failed publication or post-publication verification requires
investigation. Uploaded packages are not automatically rolled back.

Protect main through the team's normal PR review rules because direct
pushes can also trigger publication.

Automatic end-to-end publication of a new release identity must be
confirmed through GitHub Actions.
