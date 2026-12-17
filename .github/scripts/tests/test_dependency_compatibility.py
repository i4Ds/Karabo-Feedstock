"""Tests for downstream dependency compatibility resolution."""

import sys
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]

if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from dependency_scan import ScanError
from dependency_compatibility import (
    VersionRange,
    parse_wsclean_everybeam_range,
)


def cmake_content(minimum, maximum):
    return (
        'find_package(EveryBeam NO_MODULE QUIET)\n'
        'if(${EVERYBEAM_FOUND})\n'
        '  if(${EVERYBEAM_VERSION} VERSION_LESS '
        f'"{minimum}"\n'
        '     OR ${EVERYBEAM_VERSION} '
        f'VERSION_GREATER_EQUAL "{maximum}")\n'
        '    message(\n'
        '      FATAL_ERROR\n'
        '      "Incompatible EveryBeam version"\n'
        '    )\n'
        '  endif()\n'
        'endif()\n'
    )


class TestVersionRange(unittest.TestCase):

    def test_minimum_is_inclusive(self):
        self.assertTrue(
            VersionRange("0.7.4", "0.9.0").contains("0.7.4")
        )

    def test_maximum_is_exclusive(self):
        self.assertFalse(
            VersionRange("0.7.4", "0.9.0").contains("0.9.0")
        )

    def test_numeric_version_comparison(self):
        self.assertTrue(
            VersionRange("0.9.0", "0.10.0").contains("0.9.1")
        )

    def test_version_below_minimum(self):
        self.assertFalse(
            VersionRange("0.9.0", "0.10.0").contains("0.8.0")
        )

    def test_prerelease_rejected(self):
        with self.assertRaises(ScanError):
            VersionRange("0.9.0", "0.10.0").contains("0.9.2rc1")


class TestWSCleanCompatibility(unittest.TestCase):

    def test_wsclean_37(self):
        supported = parse_wsclean_everybeam_range(
            cmake_content("0.7.4", "0.9.0")
        )

        self.assertTrue(supported.contains("0.8.0"))
        self.assertFalse(supported.contains("0.9.1"))

    def test_wsclean_38(self):
        supported = parse_wsclean_everybeam_range(
            cmake_content("0.9.0", "0.10.0")
        )

        self.assertTrue(supported.contains("0.9.1"))
        self.assertFalse(supported.contains("0.8.0"))

    def test_future_version_range(self):
        supported = parse_wsclean_everybeam_range(
            cmake_content("1.2.0", "2.0.0")
        )

        self.assertTrue(supported.contains("1.5.0"))
        self.assertFalse(supported.contains("2.0.0"))

    def test_unknown_condition_rejected(self):
        with self.assertRaises(ScanError):
            parse_wsclean_everybeam_range(
                "find_package(EveryBeam)"
            )

    def test_ambiguous_conditions_rejected(self):
        content = cmake_content("0.9.0", "0.10.0")

        with self.assertRaises(ScanError):
            parse_wsclean_everybeam_range(content + content)

    def test_invalid_range_rejected(self):
        with self.assertRaises(ScanError):
            parse_wsclean_everybeam_range(
                cmake_content("0.10.0", "0.9.0")
            )





from types import SimpleNamespace
from unittest.mock import Mock, patch

from dependency_compatibility import (
    fetch_wsclean_cmake,
    resolve_wsclean_version,
)


class TestWSCleanResolver(unittest.TestCase):

    def setUp(self):
        self.dependency = SimpleNamespace(
            id="wsclean",
            source_type="gitlab-tags",
            base_url="https://gitlab.com",
            project="aroffringa/wsclean",
            ignored_versions=(),
        )
        self.http = Mock()

        self.releases = {
            "3.7.0": cmake_content("0.7.4", "0.9.0"),
            "3.8.0": cmake_content("0.9.0", "0.10.0"),
            "3.9.0": cmake_content("0.9.0", "0.10.0"),
        }

        fetch = patch(
            "dependency_compatibility.fetch_wsclean_cmake",
            side_effect=lambda version, http: self.releases[version],
        )
        discover = patch(
            "dependency_scan._gitlab_tag_candidates",
            return_value=["3.9", "3.7", "3.8"],
        )

        self.fetch = fetch.start()
        self.discover = discover.start()

        self.addCleanup(fetch.stop)
        self.addCleanup(discover.stop)

    def resolve(self, everybeam):
        return resolve_wsclean_version(
            self.dependency,
            "3.7.0",
            everybeam,
            self.http,
            3,
        )

    def test_retains_compatible_current_release(self):
        self.assertEqual(self.resolve("0.8.0"), "3.7.0")
        self.discover.assert_not_called()

    def test_selects_smallest_compatible_upgrade(self):
        self.assertEqual(self.resolve("0.9.1"), "3.8.0")
        self.discover.assert_called_once()

    def test_respects_ignored_versions(self):
        self.dependency.ignored_versions = ("3.8",)
        self.assertEqual(self.resolve("0.9.1"), "3.9.0")

    def test_ignores_prereleases(self):
        self.discover.return_value = [
            "3.8rc1",
            "3.8",
            "3.9",
        ]
        self.assertEqual(self.resolve("0.9.1"), "3.8.0")

    def test_no_compatible_release(self):
        with self.assertRaisesRegex(
            ScanError, "No compatible newer"
        ):
            self.resolve("1.0.0")

    def test_no_newer_release(self):
        self.discover.return_value = ["3.6", "3.7"]

        with self.assertRaises(ScanError):
            self.resolve("0.9.1")

    def test_upstream_failure_blocks_upgrade(self):
        self.fetch.side_effect = ScanError(
            "Upstream unavailable"
        )

        with self.assertRaisesRegex(
            ScanError, "Upstream unavailable"
        ):
            self.resolve("0.9.1")

    def test_unknown_compatibility_blocks_upgrade(self):
        self.releases["3.8.0"] = "Unknown CMake condition"

        with self.assertRaises(ScanError):
            self.resolve("0.9.1")

    def test_unexpected_registry_rejected(self):
        self.dependency.project = "other/wsclean"

        with self.assertRaises(ScanError):
            self.resolve("0.9.1")

        self.fetch.assert_not_called()


class TestWSCleanRetrieval(unittest.TestCase):

    def test_decodes_upstream_content(self):
        import base64

        content = cmake_content("0.9.0", "0.10.0")
        http = Mock()
        http.get_json.return_value = {
            "encoding": "base64",
            "content": base64.b64encode(
                content.encode("utf-8")
            ).decode("ascii"),
        }

        self.assertEqual(
            fetch_wsclean_cmake("3.8.0", http),
            content,
        )

        url = http.get_json.call_args.args[0]
        self.assertIn("ref=v3.8", url)

    def test_rejects_invalid_response(self):
        http = Mock()
        http.get_json.return_value = {}

        with self.assertRaises(ScanError):
            fetch_wsclean_cmake("3.8.0", http)

    def test_rejects_invalid_base64(self):
        http = Mock()
        http.get_json.return_value = {
            "encoding": "base64",
            "content": "!!!",
        }

        with self.assertRaises(ScanError):
            fetch_wsclean_cmake("3.8.0", http)

    def test_rejects_invalid_release_version(self):
        http = Mock()

        with self.assertRaises(ScanError):
            fetch_wsclean_cmake("3.8.1", http)

        http.get_json.assert_not_called()


if __name__ == "__main__":
    unittest.main()
