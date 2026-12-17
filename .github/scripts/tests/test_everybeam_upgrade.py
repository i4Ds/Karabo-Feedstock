"""Regression tests for automated EveryBeam upgrade preparation."""

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import sys

SCRIPTS_DIR = Path(__file__).resolve().parents[1]
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from dependency_scan import ScanError
from prepare_dependency_upgrade import (
    apply_changes,
    main,
    prepare_everybeam_changes,
    prepare_everybeam_coordinated_changes,
    resolve_everybeam_tag,
)


OLD_SHA = "49b61d96785f700cbc200b220478a66b4fedf2d0"
NEW_SHA = "dd80f46b45fd658c8008a41fe1f8b610b9a2ebb8"


class TestEveryBeamTag(unittest.TestCase):
    @patch("subprocess.run")
    def test_valid_upstream_tag(self, run):
        run.return_value = SimpleNamespace(
            returncode=0,
            stdout=f"{NEW_SHA}\trefs/tags/v0.9.1\n",
        )

        self.assertEqual(resolve_everybeam_tag("0.9.1"), NEW_SHA)
        args = run.call_args.args[0]
        self.assertIn("refs/tags/v0.9.1", args)

    @patch("subprocess.run")
    def test_missing_upstream_tag(self, run):
        run.return_value = SimpleNamespace(
            returncode=2,
            stdout="",
        )

        with self.assertRaises(ScanError):
            resolve_everybeam_tag("0.9.1")

    @patch("subprocess.run")
    def test_rejects_unexpected_tag_response(self, run):
        run.return_value = SimpleNamespace(
            returncode=0,
            stdout=f"{NEW_SHA}\trefs/tags/v0.9.2\n",
        )

        with self.assertRaises(ScanError):
            resolve_everybeam_tag("0.9.1")


class TestEveryBeamPreparation(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        directory = self.root / "everybeam"
        directory.mkdir()

        self.recipe_path = directory / "meta.yaml"
        self.release_path = directory / "release.json"

        self.recipe = (
            "package:\n"
            "  name: everybeam\n"
            "source:\n"
            "  git_url: https://git.astron.nl/RD/EveryBeam.git\n"
            f"  git_rev: {OLD_SHA}\n"
            "build:\n"
            "  number: 0\n"
        )
        self.recipe_path.write_text(self.recipe, encoding="utf-8")
        self.release_path.write_text(
            json.dumps({"version": "0.8.0", "build_number": 0}) + "\n",
            encoding="utf-8",
        )

        self.registry = SimpleNamespace(
            settings=SimpleNamespace(http_timeout_seconds=20)
        )
        self.dependency = SimpleNamespace(
            id="everybeam",
            source_type="gitlab-tags",
            version_variables=["EVERYBEAM_VERSION"],
            recipes=["everybeam/meta.yaml"],
            version_file="everybeam/release.json",
        )

    @patch(
        "prepare_dependency_upgrade.resolve_everybeam_tag",
        return_value=NEW_SHA,
    )
    def test_prepares_exactly_two_files(self, resolve):
        changes = prepare_everybeam_changes(
            self.root,
            self.registry,
            self.dependency,
            {"EVERYBEAM_VERSION": "0.8.0"},
            "0.9.1",
        )

        self.assertEqual(
            set(changes),
            {self.recipe_path, self.release_path},
        )
        self.assertIn(NEW_SHA, changes[self.recipe_path][1])
        self.assertNotIn(OLD_SHA, changes[self.recipe_path][1])

        metadata = json.loads(changes[self.release_path][1])
        self.assertEqual(metadata["version"], "0.9.1")
        self.assertEqual(metadata["build_number"], 0)

        # Preparing changes must not write them.
        self.assertEqual(
            self.recipe_path.read_text(encoding="utf-8"),
            self.recipe,
        )
        self.assertEqual(
            json.loads(self.release_path.read_text(encoding="utf-8"))["version"],
            "0.8.0",
        )
        resolve.assert_called_once_with("0.9.1", 20)

    @patch("prepare_dependency_upgrade.resolve_everybeam_tag")
    def test_rejects_unexpected_repository(self, resolve):
        self.recipe_path.write_text(
            self.recipe.replace(
                "https://git.astron.nl/RD/EveryBeam.git",
                "https://example.com/other.git",
            ),
            encoding="utf-8",
        )

        with self.assertRaises(ScanError):
            prepare_everybeam_changes(
                self.root,
                self.registry,
                self.dependency,
                {"EVERYBEAM_VERSION": "0.8.0"},
                "0.9.1",
            )

        resolve.assert_not_called()

    @patch("prepare_dependency_upgrade.resolve_everybeam_tag")
    def test_rejects_mismatched_release_version(self, resolve):
        self.release_path.write_text(
            '{"version": "0.7.0", "build_number": 0}\n',
            encoding="utf-8",
        )

        with self.assertRaises(ScanError):
            prepare_everybeam_changes(
                self.root,
                self.registry,
                self.dependency,
                {"EVERYBEAM_VERSION": "0.8.0"},
                "0.9.1",
            )

        resolve.assert_not_called()


class TestCoordinatedEveryBeamPreparation(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

        self.everybeam = SimpleNamespace(
            id="everybeam",
            name="EveryBeam",
            source_type="gitlab-tags",
            version_variables=["EVERYBEAM_VERSION"],
            recipes=["everybeam/meta.yaml"],
            version_file="everybeam/release.json",
            downstream=["wsclean"],
        )

        self.wsclean = SimpleNamespace(
            id="wsclean",
            name="WSClean",
            source_type="gitlab-tags",
            base_url="https://gitlab.com",
            project="aroffringa/wsclean",
            version_variables=["WSCLEAN_VERSION"],
            recipes=["wsclean/meta.yaml"],
            version_file="wsclean/release.json",
            ignored_versions=[],
        )

        self.registry = SimpleNamespace(
            settings=SimpleNamespace(
                http_timeout_seconds=20,
                max_pages=3,
            ),
            dependencies=[self.everybeam, self.wsclean],
        )

        self.versions = {
            "EVERYBEAM_VERSION": "0.8.0",
            "WSCLEAN_VERSION": "3.7.0",
        }

        files = {
            "everybeam/meta.yaml": (
                "package:\n"
                "  name: everybeam\n"
                "source:\n"
                "  git_url: https://git.astron.nl/RD/EveryBeam.git\n"
                f"  git_rev: {OLD_SHA}\n"
            ),
            "everybeam/release.json": (
                '{"version": "0.8.0", "build_number": 2}\n'
            ),
            "wsclean/meta.yaml": (
                "package:\n"
                "  version: {{ WSCLEAN_VERSION_ALT }}\n"
                "source:\n"
                "  git_url: https://gitlab.com/aroffringa/wsclean.git\n"
                '  git_tag: "v{{ WSCLEAN_VERSION[:-2] }}"\n'
            ),
            "wsclean/release.json": (
                '{"version": "3.7.0", "build_number": 1}\n'
            ),
        }

        self.originals = {}

        for filename, content in files.items():
            path = self.root / filename
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
            self.originals[path] = content

        self.resolve = self.start_patch(
            "resolve_wsclean_version",
            return_value="3.8.0",
        )
        self.resolve_tag = self.start_patch(
            "resolve_everybeam_tag",
            return_value=NEW_SHA,
        )
        self.verify_tag = self.start_patch(
            "verify_wsclean_tag",
        )

    def start_patch(self, name, **kwargs):
        patcher = patch(
            f"prepare_dependency_upgrade.{name}",
            **kwargs,
        )
        mocked = patcher.start()
        self.addCleanup(patcher.stop)
        return mocked

    def prepare(self):
        return prepare_everybeam_coordinated_changes(
            self.root,
            self.registry,
            self.everybeam,
            {"EVERYBEAM_VERSION": "0.8.0"},
            "0.9.1",
            self.versions,
        )

    def assert_files_unchanged(self):
        for path, original in self.originals.items():
            self.assertEqual(
                path.read_text(encoding="utf-8"),
                original,
            )

    def test_compatible_wsclean_remains_unchanged(self):
        self.resolve.return_value = "3.7.0"

        changes = self.prepare()

        self.assertEqual(
            set(changes),
            {
                self.root / "everybeam/meta.yaml",
                self.root / "everybeam/release.json",
            },
        )
        self.verify_tag.assert_not_called()
        self.assert_files_unchanged()

    def test_incompatible_wsclean_triggers_upgrade(self):
        changes = self.prepare()

        self.assertEqual(
            set(changes),
            {
                self.root / "everybeam/meta.yaml",
                self.root / "everybeam/release.json",
                self.root / "wsclean/release.json",
            },
        )

        metadata = json.loads(
            changes[self.root / "wsclean/release.json"][1]
        )

        self.assertEqual(metadata["version"], "3.8.0")
        self.assertEqual(metadata["build_number"], 0)

        self.verify_tag.assert_called_once_with("3.8.0", 20)
        self.assert_files_unchanged()

    def test_no_compatible_release_blocks_upgrade(self):
        self.resolve.side_effect = ScanError(
            "No compatible newer WSClean release found"
        )

        with self.assertRaises(ScanError):
            self.prepare()

        self.resolve_tag.assert_not_called()
        self.verify_tag.assert_not_called()
        self.assert_files_unchanged()

    def test_upstream_failure_blocks_upgrade(self):
        self.resolve.side_effect = ScanError(
            "Upstream unavailable"
        )

        with self.assertRaises(ScanError):
            self.prepare()

        self.resolve_tag.assert_not_called()
        self.assert_files_unchanged()

    def test_missing_downstream_configuration(self):
        self.everybeam.downstream = []

        with self.assertRaises(ScanError):
            self.prepare()

        self.resolve.assert_not_called()
        self.assert_files_unchanged()

    def test_missing_wsclean_registry_entry(self):
        self.registry.dependencies = [self.everybeam]

        with self.assertRaises(ScanError):
            self.prepare()

        self.resolve.assert_not_called()
        self.assert_files_unchanged()

    def test_rejects_downstream_downgrade(self):
        self.resolve.return_value = "3.6.0"

        with self.assertRaises(ScanError):
            self.prepare()

        self.verify_tag.assert_not_called()
        self.assert_files_unchanged()

    def test_downstream_preparation_failure(self):
        self.verify_tag.side_effect = ScanError(
            "WSClean tag verification failed"
        )

        with self.assertRaises(ScanError):
            self.prepare()

        self.assert_files_unchanged()

    def test_apply_coordinated_changes(self):
        changes = self.prepare()
        apply_changes(changes)

        for package, expected in (
            ("everybeam", "0.9.1"),
            ("wsclean", "3.8.0"),
        ):
            metadata = json.loads(
                (self.root / package / "release.json")
                .read_text(encoding="utf-8")
            )

            self.assertEqual(metadata["version"], expected)
            self.assertEqual(metadata["build_number"], 0)

        self.assertIn(
            NEW_SHA,
            (self.root / "everybeam/meta.yaml")
            .read_text(encoding="utf-8"),
        )

        self.assertEqual(
            (self.root / "wsclean/meta.yaml")
            .read_text(encoding="utf-8"),
            self.originals[self.root / "wsclean/meta.yaml"],
        )

    def run_cli(self, write=False, expected_downstream_version=None):
        self.start_patch(
            "load_registry",
            return_value=self.registry,
        )
        self.start_patch(
            "load_declared_versions",
            return_value=self.versions,
        )
        self.start_patch("validate_registry")

        args = [
            "--dependency", "everybeam",
            "--version", "0.9.1",
        ]

        if expected_downstream_version is not None:
            args.extend([
                "--expected-downstream-version",
                expected_downstream_version,
            ])

        if write:
            args.append("--write")

        main(args, root=self.root)

    def test_cli_read_only_does_not_modify_files(self):
        self.run_cli()
        self.assert_files_unchanged()

    def test_cli_write_applies_both_upgrades(self):
        self.run_cli(write=True)

        for package, expected in (
            ("everybeam", "0.9.1"),
            ("wsclean", "3.8.0"),
        ):
            metadata = json.loads(
                (self.root / package / "release.json")
                .read_text(encoding="utf-8")
            )
            self.assertEqual(metadata["version"], expected)

    def test_cli_accepts_approved_downstream_version(self):
        self.run_cli(
            write=True,
            expected_downstream_version="3.8.0",
        )

        metadata = json.loads(
            (self.root / "wsclean/release.json")
            .read_text(encoding="utf-8")
        )
        self.assertEqual(metadata["version"], "3.8.0")

    def test_cli_rejects_changed_downstream_version(self):
        with self.assertRaises(ScanError):
            self.run_cli(
                write=True,
                expected_downstream_version="3.9.0",
            )

        self.resolve_tag.assert_not_called()
        self.verify_tag.assert_not_called()
        self.assert_files_unchanged()

    def test_cli_rejects_empty_downstream_approval(self):
        with self.assertRaises(ScanError):
            self.run_cli(
                write=True,
                expected_downstream_version="",
            )

        self.assert_files_unchanged()

    def test_cli_write_failure_preserves_originals(self):
        self.verify_tag.side_effect = ScanError(
            "WSClean tag verification failed"
        )

        with self.assertRaises(ScanError):
            self.run_cli(write=True)

        self.assert_files_unchanged()


if __name__ == "__main__":
    unittest.main()
