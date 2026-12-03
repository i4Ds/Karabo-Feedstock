"""Plan and verify local validation artifacts (standard library only)."""
import hashlib
import json
from pathlib import Path

RUNNERS = {
    "oskar": "native",
    "everybeam": "native",
    "ska-sdp-func": "native",
    "ska-telmodel": "noarch",
    "ska-sdp-datamodels": "noarch",
}


def packages(raw, legacy=""):
    names = json.loads(raw or "[]")
    if not isinstance(names, list) or any(not isinstance(n, str) for n in names):
        raise ValueError("dependencyArtifacts must be a JSON string array")
    if legacy:
        names.append(legacy)
    if len(set(names)) != len(names) or any(n not in RUNNERS for n in names):
        raise ValueError("unknown or duplicate dependency artifact")
    return names


def artifact_pattern(names, runner):
    if runner not in {"ubuntu-latest", "ubuntu-24.04-arm", "ubuntu-22.04"}:
        raise ValueError("unsupported runner")
    values = [f"validation-{n}-{runner if RUNNERS[n] == 'native' else 'ubuntu-latest'}" for n in names]
    return "{" + ",".join(values) + "}" if len(values) > 1 else (values[0] if values else "")


def artifact_lists(registry, affected):
    parents = {d.id: set() for d in registry.dependencies}
    for d in registry.dependencies:
        for child in d.downstream:
            parents[child].add(d.id)
    result = {}
    for child in ("wsclean", "ska-sdp-datamodels", "ska-sdp-func-python"):
        pending = list(parents[child])
        seen = set()
        while pending:
            name = pending.pop()
            if name not in seen:
                seen.add(name)
                pending.extend(parents[name])
        names = sorted(n for n in seen if affected.get(n))
        packages(json.dumps(names))
        result[child.replace("-", "_") + "_artifacts"] = json.dumps(names) if names else ""
    return result


def expected_versions(repo_root, names):
    from dependency_scan import load_registry, load_declared_versions
    registry = load_registry(repo_root / ".github/dependency-scan.toml")
    declared = load_declared_versions(registry, repo_root)
    result = {}
    for name in names:
        node = next(d for d in registry.dependencies if d.id == name)
        versions = {declared[v] for v in node.version_variables}
        if len(versions) != 1:
            raise ValueError(f"inconsistent release version for {name}")
        result[name] = versions.pop()
    return result


def archives(channel, name, subdir, expected=None):
    result = []
    if subdir not in {"linux-64", "linux-aarch64"}:
        raise ValueError(f"unsupported target subdir: {subdir}")
    folders = ("noarch",) if RUNNERS[name] == "noarch" else (subdir,)
    for folder in folders:
        for path in (channel / folder).glob("*.conda"):
            parts = path.stem.rsplit("-", 2)
            if len(parts) == 3 and parts[0] == name:
                if expected is not None and parts[1] != expected:
                    raise ValueError(f"unexpected artifact version for {name}: {parts[1]} != {expected}")
                result.append(path)
    if not result:
        raise ValueError(f"missing local artifact for {name} ({subdir})")
    return result


def verify(channel, prefix, names, subdir, expected=None):
    records = [json.loads(p.read_text()) for p in (prefix / "conda-meta").glob("*.json")]
    for name in names:
        version = expected[name] if expected is not None else None
        candidates = archives(channel, name, subdir, version)
        installed = [r for r in records if r.get("name") == name]
        if len(installed) != 1:
            raise ValueError(f"expected one installed record for {name}")
        record = installed[0]
        if version is not None and record.get("version") != version:
            raise ValueError(f"installed {name} has unexpected release version")
        matches = [p for p in candidates if p.name == record.get("fn") and p.parent.name == record.get("subdir")]
        if len(matches) != 1:
            raise ValueError(f"installed {name} does not match local artifact")
        with matches[0].open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        if record.get("sha256") != digest:
            raise ValueError(f"installed {name} checksum differs from local artifact")
        print(f"Verified {name}: {record['version']} ({record['subdir']}) {digest}")
