"""Tests for centralized publication planning."""

import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from io import StringIO


sys.path.insert(
    0, str(Path(__file__).resolve().parents[1])
)

from publication_plan import (
    Release,
    parse_release,
    PUBLICATION_TARGETS,
    PACKAGE_PLATFORMS,
    expected_variants,
    expected_build_number,
    publication_state,
    fetch_package_files,
    check_publication,
    filter_publication_targets,
    validate_upstream_availability,
    verify_publication_targets,
    publication_plan,
)


class PublicationPlanTests(unittest.TestCase):

    def plan(self, changes):
        def read_release(root, revision, dependency):
            before, after = changes.get(
                dependency,
                (Release("1.0.0", 0), Release("1.0.0", 0)),
            )
            return before if revision == "base" else after

        with patch(
            "publication_plan.release_at_revision",
            side_effect=read_release,
        ):
            return publication_plan(
                Path("."), "base", "head"
            )

    def test_unchanged_releases(self):
        self.assertEqual(self.plan({}), {})

    def test_new_version(self):
        result = self.plan({
            "aotools": (
                Release("1.0.8", 1),
                Release("1.0.9", 0),
            )
        })

        self.assertEqual(result, {
            "aotools": {
                "dependency": "aotools",
                "version": "1.0.9",
                "build_number": 0,
            }
        })

    def test_build_number_increment(self):
        result = self.plan({
            "finufft": (
                Release("2.2.0", 2),
                Release("2.2.0", 3),
            )
        })
        self.assertEqual(
            result["finufft"]["build_number"], 3
        )

    def test_coupled_oskar_packages(self):
        result = self.plan({
            "oskar": (
                Release("2.12.2", 1),
                Release("2.13.0", 0),
            )
        })
        self.assertEqual(
            set(result), {"oskar", "oskarpy"}
        )
        self.assertEqual(
            result["oskar"], result["oskarpy"]
        )

    def test_pybdsf_package_name(self):
        result = self.plan({
            "pybdsf": (
                Release("1.14.1", 1),
                Release("1.14.2", 0),
            )
        })
        self.assertEqual(set(result), {"bdsf"})

    def test_downstream_not_automatically_published(self):
        result = self.plan({
            "everybeam": (
                Release("0.8.0", 2),
                Release("0.8.1", 0),
            )
        })
        self.assertEqual(set(result), {"everybeam"})

    def test_version_downgrade(self):
        with self.assertRaises(ValueError):
            self.plan({
                "aotools": (
                    Release("1.0.8", 0),
                    Release("1.0.7", 1),
                )
            })

    def test_build_number_downgrade(self):
        with self.assertRaises(ValueError):
            self.plan({
                "finufft": (
                    Release("2.2.0", 2),
                    Release("2.2.0", 1),
                )
            })

    def test_invalid_metadata(self):
        for data in (
            [],
            {},
            {"version": "invalid", "build_number": 0},
            {"version": "1.0.0", "build_number": -1},
            {"version": "1.0.0", "build_number": True},
            {"version": "1.0.0", "build_number": "0"},
        ):
            with self.subTest(data=data):
                with self.assertRaises(ValueError):
                    parse_release(json.dumps(data))

    def test_valid_metadata(self):
        self.assertEqual(
            parse_release(
                '{"version":"1.0.8","build_number":1}'
            ),
            Release("1.0.8", 1),
        )



class PublicationStateTests(unittest.TestCase):

    def artifact(
        self,
        package,
        platform="linux-64",
        build_string="py312h123_0",
        build_number=0,
        version="1.0.0",
        labels=None,
    ):
        return {
            "version": version,
            "basename": (
                f"{platform}/{package}-{version}-{build_string}.conda"
            ),
            "attrs": {
                "build_number": build_number,
                "build": build_string,
            },
            "labels": ["main"] if labels is None else labels,
        }

    def idg_files(self, build=0):
        return [
            self.artifact(
                "idg",
                build_string=f"nompi_h123_{build + 100}",
                build_number=build + 100,
            ),
            self.artifact(
                "idg",
                build_string=f"mpi_mpich_h123_{build}",
                build_number=build,
            ),
            self.artifact(
                "idg",
                build_string=f"mpi_openmpi_h123_{build}",
                build_number=build,
            ),
        ]

    def test_package_matrix(self):
        packages = {
            package
            for targets in PUBLICATION_TARGETS.values()
            for package in targets
        }

        self.assertEqual(packages, set(PACKAGE_PLATFORMS))
        self.assertEqual(len(packages), 15)
        self.assertEqual(
            sum(len(expected_variants(p)) for p in packages),
            24,
        )

    def test_missing_publication(self):
        self.assertEqual(
            publication_state("aotools", [], "1.0.0", 0),
            "missing",
        )

    def test_complete_amd64(self):
        files = [self.artifact("aotools")]

        self.assertEqual(
            publication_state("aotools", files, "1.0.0", 0),
            "complete",
        )

    def test_complete_native_architectures(self):
        files = [
            self.artifact("tools21cm", platform=platform)
            for platform in ("linux-64", "linux-aarch64")
        ]

        self.assertEqual(
            publication_state("tools21cm", files, "1.0.0", 0),
            "complete",
        )

    def test_partial_native_publication(self):
        files = [self.artifact("tools21cm")]

        with self.assertRaisesRegex(ValueError, "Partial"):
            publication_state("tools21cm", files, "1.0.0", 0)

    def test_complete_noarch(self):
        files = [
            self.artifact(
                "eidos",
                platform="noarch",
                build_string="pyhd8ed1ab_0",
            )
        ]

        self.assertEqual(
            publication_state("eidos", files, "1.0.0", 0),
            "complete",
        )

    def test_complete_oskar(self):
        files = [
            self.artifact(
                "oskar",
                platform=platform,
                build_string="h123_0",
            )
            for platform in ("linux-64", "linux-aarch64")
        ]

        self.assertEqual(
            publication_state("oskar", files, "1.0.0", 0),
            "complete",
        )

    def test_complete_oskarpy(self):
        files = [
            self.artifact("oskarpy", platform=platform)
            for platform in ("linux-64", "linux-aarch64")
        ]

        self.assertEqual(
            publication_state("oskarpy", files, "1.0.0", 0),
            "complete",
        )

    def test_complete_idg(self):
        self.assertEqual(
            publication_state(
                "idg", self.idg_files(), "1.0.0", 0
            ),
            "complete",
        )

    def test_idg_build_number_offset(self):
        self.assertEqual(
            expected_build_number("idg", "nompi", 2), 102
        )
        self.assertEqual(
            expected_build_number("idg", "mpich", 2), 2
        )
        self.assertEqual(
            expected_build_number("idg", "openmpi", 2), 2
        )
        self.assertEqual(
            publication_state(
                "idg", self.idg_files(build=2), "1.0.0", 2
            ),
            "complete",
        )

    def test_partial_idg(self):
        files = self.idg_files()

        for index in range(len(files)):
            with self.subTest(missing=index):
                partial = files[:index] + files[index + 1:]

                with self.assertRaisesRegex(ValueError, "Partial"):
                    publication_state(
                        "idg", partial, "1.0.0", 0
                    )

    def test_idg_incorrect_nompi_offset(self):
        files = self.idg_files()
        files[0] = self.artifact(
            "idg", build_string="nompi_h123_0"
        )

        with self.assertRaisesRegex(ValueError, "Partial"):
            publication_state("idg", files, "1.0.0", 0)

    def test_unrelated_records(self):
        files = [
            self.artifact("aotools", version="0.9.0"),
            self.artifact(
                "aotools",
                build_number=1,
                build_string="py312h123_1",
            ),
            self.artifact("aotools", labels=["dev"]),
            self.artifact(
                "aotools", platform="linux-aarch64"
            ),
        ]

        self.assertEqual(
            publication_state("aotools", files, "1.0.0", 0),
            "missing",
        )

    def test_duplicate_records_do_not_hide_partial(self):
        record = self.artifact("tools21cm")

        with self.assertRaisesRegex(ValueError, "Partial"):
            publication_state(
                "tools21cm", [record, record], "1.0.0", 0
            )

    def test_historical_python_variant(self):
        files = [
            self.artifact(
                "aotools", build_string="py311h123_0"
            )
        ]

        self.assertEqual(
            publication_state("aotools", files, "1.0.0", 0),
            "missing",
        )

    def test_historical_and_current_python_variants(self):
        files = [
            self.artifact("aotools", build_string=build)
            for build in (
                "py310h123_0",
                "py311h123_0",
                "py312h123_0",
            )
        ]

        self.assertEqual(
            publication_state("aotools", files, "1.0.0", 0),
            "complete",
        )

    def test_historical_python_does_not_hide_partial(self):
        files = [
            self.artifact("oskarpy"),
            self.artifact(
                "oskarpy",
                platform="linux-aarch64",
                build_string="py310h123_0",
            ),
        ]

        with self.assertRaisesRegex(ValueError, "Partial"):
            publication_state("oskarpy", files, "1.0.0", 0)

    def test_legacy_oskar_only(self):
        files = [
            self.artifact("oskar", build_string="_0")
        ]

        self.assertEqual(
            publication_state("oskar", files, "1.0.0", 0),
            "missing",
        )

    def test_legacy_and_current_oskar(self):
        files = [
            self.artifact("oskar", build_string="_0"),
            self.artifact("oskar", build_string="h123_0"),
            self.artifact(
                "oskar",
                platform="linux-aarch64",
                build_string="h456_0",
            ),
        ]

        self.assertEqual(
            publication_state("oskar", files, "1.0.0", 0),
            "complete",
        )

    def test_legacy_oskar_does_not_hide_partial(self):
        files = [
            self.artifact("oskar", build_string="h123_0"),
            self.artifact(
                "oskar",
                platform="linux-aarch64",
                build_string="_0",
            ),
        ]

        with self.assertRaisesRegex(ValueError, "Partial"):
            publication_state("oskar", files, "1.0.0", 0)

    def test_historical_seqfile_current_python(self):
        files = [
            self.artifact(
                "seqfile",
                build_string="py312_2",
                build_number=2,
            )
        ]

        self.assertEqual(
            publication_state("seqfile", files, "1.0.0", 2),
            "complete",
        )

    def test_historical_seqfile_old_python(self):
        files = [
            self.artifact(
                "seqfile",
                build_string="py310_2",
                build_number=2,
            )
        ]

        self.assertEqual(
            publication_state("seqfile", files, "1.0.0", 2),
            "missing",
        )

    def test_unknown_build_format(self):
        files = [
            self.artifact(
                "aotools", build_string="unknown_0"
            )
        ]

        with self.assertRaisesRegex(
            ValueError, "Unrecognized build string"
        ):
            publication_state("aotools", files, "1.0.0", 0)


    def test_inconsistent_build_number(self):
        files = [
            self.artifact(
                "aotools", build_string="py312h123_1"
            )
        ]

        with self.assertRaises(ValueError):
            publication_state("aotools", files, "1.0.0", 0)

    def test_malformed_records(self):
        invalid = [
            None,
            {},
            [None],
            [{"version": "1.0.0", "attrs": None}],
        ]

        for files in invalid:
            with self.subTest(files=files):
                with self.assertRaises(ValueError):
                    publication_state(
                        "aotools", files, "1.0.0", 0
                    )

    def test_api_success(self):
        files = [self.artifact("aotools")]

        with patch(
            "publication_plan.urlopen",
            return_value=StringIO(json.dumps({"files": files})),
        ) as request:
            self.assertEqual(
                fetch_package_files("aotools"), files
            )

        request.assert_called_once_with(
            "https://api.anaconda.org/package/i4ds/aotools",
            timeout=30,
        )

    def test_api_404(self):
        error = HTTPError(
            "https://api.anaconda.org/package/i4ds/aotools",
            404, "Not found", None, None,
        )

        with patch(
            "publication_plan.urlopen", side_effect=error
        ):
            self.assertEqual(
                fetch_package_files("aotools"), []
            )

    def test_api_server_failure(self):
        error = HTTPError(
            "https://api.anaconda.org/package/i4ds/aotools",
            503, "Unavailable", None, None,
        )

        with patch(
            "publication_plan.urlopen", side_effect=error
        ):
            with self.assertRaises(HTTPError):
                fetch_package_files("aotools")

    def test_api_network_failure(self):
        with patch(
            "publication_plan.urlopen",
            side_effect=URLError("Network unavailable"),
        ):
            with self.assertRaises(URLError):
                fetch_package_files("aotools")

    def test_api_malformed_response(self):
        for data in ([], {}, {"files": None}, {"files": {}}):
            with self.subTest(data=data):
                with patch(
                    "publication_plan.urlopen",
                    return_value=StringIO(json.dumps(data)),
                ):
                    with self.assertRaises(ValueError):
                        fetch_package_files("aotools")

    def test_unsupported_package(self):
        with patch("publication_plan.urlopen") as request:
            with self.assertRaises(ValueError):
                fetch_package_files("unknown-package")

        request.assert_not_called()

    def test_reject_newer_published_version(self):
        files = [
            self.artifact("aotools", version="1.1.0")
        ]

        with patch(
            "publication_plan.fetch_package_files",
            return_value=files,
        ):
            with self.assertRaisesRegex(ValueError, "Outdated"):
                check_publication("aotools", "1.0.0", 0)

    def test_reject_higher_published_build(self):
        files = [
            self.artifact(
                "aotools",
                build_string="py312h123_3",
                build_number=3,
            )
        ]

        with patch(
            "publication_plan.fetch_package_files",
            return_value=files,
        ):
            with self.assertRaisesRegex(ValueError, "Outdated"):
                check_publication("aotools", "1.0.0", 0)

    def test_allow_new_version_with_reset_build(self):
        files = [
            self.artifact(
                "aotools",
                build_string="py312h123_5",
                build_number=5,
            )
        ]

        with patch(
            "publication_plan.fetch_package_files",
            return_value=files,
        ):
            self.assertEqual(
                check_publication("aotools", "1.1.0", 0),
                "missing",
            )

    def test_allow_build_increment(self):
        files = [self.artifact("aotools")]

        with patch(
            "publication_plan.fetch_package_files",
            return_value=files,
        ):
            self.assertEqual(
                check_publication("aotools", "1.0.0", 1),
                "missing",
            )

    def test_ignore_higher_dev_build(self):
        files = [
            self.artifact(
                "aotools",
                build_string="py312h123_1000",
                build_number=1000,
                labels=["dev"],
            )
        ]

        with patch(
            "publication_plan.fetch_package_files",
            return_value=files,
        ):
            self.assertEqual(
                check_publication("aotools", "1.0.0", 0),
                "missing",
            )

    def test_ignore_higher_old_python_build(self):
        files = [
            self.artifact(
                "aotools",
                build_string="py311h123_5",
                build_number=5,
            )
        ]

        with patch(
            "publication_plan.fetch_package_files",
            return_value=files,
        ):
            self.assertEqual(
                check_publication("aotools", "1.0.0", 0),
                "missing",
            )

    def test_idg_offset_does_not_trigger_outdated(self):
        with patch(
            "publication_plan.fetch_package_files",
            return_value=self.idg_files(build=2),
        ):
            self.assertEqual(
                check_publication("idg", "1.0.0", 2),
                "complete",
            )

    def test_reject_higher_idg_variant_build(self):
        for record in self.idg_files(build=3):
            with self.subTest(record=record):
                with patch(
                    "publication_plan.fetch_package_files",
                    return_value=[record],
                ):
                    with self.assertRaisesRegex(
                        ValueError, "Outdated"
                    ):
                        check_publication("idg", "1.0.0", 2)

    def test_reject_higher_legacy_oskar_build(self):
        files = [
            self.artifact(
                "oskar",
                build_string="_3",
                build_number=3,
            )
        ]

        with patch(
            "publication_plan.fetch_package_files",
            return_value=files,
        ):
            with self.assertRaisesRegex(ValueError, "Outdated"):
                check_publication("oskar", "1.0.0", 0)

    def test_check_publication(self):
        with patch(
            "publication_plan.fetch_package_files",
            return_value=[self.artifact("aotools")],
        ) as fetch:
            self.assertEqual(
                check_publication("aotools", "1.0.0", 0),
                "complete",
            )

        fetch.assert_called_once_with("aotools")


class PublicationFilterTests(unittest.TestCase):

    def setUp(self):
        self.targets = {
            "aotools": {
                "dependency": "aotools",
                "version": "1.0.9",
                "build_number": 0,
            },
            "tools21cm": {
                "dependency": "tools21cm",
                "version": "2.4.4",
                "build_number": 0,
            },
        }

    @patch("publication_plan.check_publication")
    def test_empty_plan(self, check):
        self.assertEqual(filter_publication_targets({}), {})
        check.assert_not_called()

    @patch("publication_plan.check_publication")
    def test_complete_and_missing(self, check):
        check.side_effect = ["complete", "missing"]

        self.assertEqual(
            filter_publication_targets(self.targets),
            {"tools21cm": self.targets["tools21cm"]},
        )

    @patch("publication_plan.check_publication")
    def test_partial_publication(self, check):
        check.side_effect = ValueError("Partial publication")

        with self.assertRaises(ValueError):
            filter_publication_targets(self.targets)

    @patch("publication_plan.check_publication")
    def test_api_failure(self, check):
        check.side_effect = URLError("Network unavailable")

        with self.assertRaises(URLError):
            filter_publication_targets(self.targets)


class UpstreamAvailabilityTests(unittest.TestCase):

    def setUp(self):
        self.root = Path(".")
        self.head = "head"
        self.release = Release("1.0.0", 2)

    @patch("publication_plan.fetch_package_files", return_value=[])
    @patch("publication_plan.publication_state")
    @patch("publication_plan.release_at_revision")
    def test_no_upstream_required(self, read, check, fetch):
        validate_upstream_availability(
            self.root, self.head, {"aotools": {}}
        )
        read.assert_not_called()
        check.assert_not_called()
        fetch.assert_not_called()

    @patch("publication_plan.fetch_package_files", return_value=[])
    @patch("publication_plan.publication_state")
    @patch("publication_plan.release_at_revision")
    def test_selected_upstream(self, read, check, fetch):
        validate_upstream_availability(
            self.root,
            self.head,
            {"wsclean": {}, "everybeam": {}},
        )
        read.assert_not_called()
        check.assert_not_called()
        fetch.assert_not_called()

    @patch("publication_plan.fetch_package_files", return_value=[])
    @patch("publication_plan.publication_state")
    @patch("publication_plan.release_at_revision")
    def test_complete_upstream(self, read, check, fetch):
        read.return_value = self.release
        check.return_value = "complete"

        validate_upstream_availability(
            self.root, self.head, {"wsclean": {}}
        )

        read.assert_called_once_with(
            self.root, self.head, "everybeam"
        )
        fetch.assert_called_once_with("everybeam")
        check.assert_called_once_with(
            "everybeam", [], "1.0.0", 2
        )

    @patch("publication_plan.fetch_package_files", return_value=[])
    @patch("publication_plan.publication_state")
    @patch("publication_plan.release_at_revision")
    def test_missing_upstream(self, read, check, fetch):
        read.return_value = self.release
        check.return_value = "missing"

        with self.assertRaisesRegex(
            ValueError, "Unavailable upstream"
        ):
            validate_upstream_availability(
                self.root, self.head, {"wsclean": {}}
            )

    @patch("publication_plan.fetch_package_files", return_value=[])
    @patch("publication_plan.publication_state")
    @patch("publication_plan.release_at_revision")
    def test_partial_upstream(self, read, check, fetch):
        read.return_value = self.release
        check.side_effect = ValueError("Partial publication")

        with self.assertRaisesRegex(ValueError, "Partial"):
            validate_upstream_availability(
                self.root, self.head, {"oskarpy": {}}
            )

    @patch("publication_plan.fetch_package_files", return_value=[])
    @patch("publication_plan.publication_state")
    @patch("publication_plan.release_at_revision")
    def test_transitive_upstream(self, read, check, fetch):
        read.return_value = self.release
        check.return_value = "complete"

        validate_upstream_availability(
            self.root,
            self.head,
            {"ska-sdp-func-python": {}},
        )

        self.assertEqual(
            {call.args[0] for call in check.call_args_list},
            {
                "ska-sdp-datamodels",
                "ska-sdp-func",
                "ska-telmodel",
            },
        )

    @patch("publication_plan.fetch_package_files", return_value=[])
    @patch("publication_plan.publication_state")
    @patch("publication_plan.release_at_revision")
    def test_upstream_api_failure(self, read, check, fetch):
        read.return_value = self.release
        fetch.side_effect = URLError("Network unavailable")

        with self.assertRaises(URLError):
            validate_upstream_availability(
                self.root, self.head, {"wsclean": {}}
            )


    @patch("publication_plan.fetch_package_files")
    @patch("publication_plan.release_at_revision")
    def test_newer_upstream_does_not_block_available_release(
        self, read, fetch
    ):
        read.return_value = self.release

        fetch.return_value = [
            {
                "version": version,
                "basename": (
                    f"{platform}/everybeam-{version}-"
                    f"py312h123_{build}.conda"
                ),
                "attrs": {
                    "build_number": build,
                    "build": f"py312h123_{build}",
                },
                "labels": ["main"],
            }
            for version, build in (
                ("1.0.0", 2),
                ("1.1.0", 0),
            )
            for platform in ("linux-64", "linux-aarch64")
        ]

        validate_upstream_availability(
            self.root, self.head, {"wsclean": {}}
        )

        fetch.assert_called_once_with("everybeam")


class PublicationVerificationTests(unittest.TestCase):

    def setUp(self):
        self.targets = {
            "aotools": {
                "version": "1.0.0",
                "build_number": 0,
            },
        }

    @patch("publication_plan.fetch_package_files")
    def test_empty_verification(self, fetch):
        verify_publication_targets({})
        fetch.assert_not_called()

    @patch("publication_plan.publication_state")
    @patch("publication_plan.fetch_package_files")
    def test_complete_verification(self, fetch, state):
        fetch.return_value = []
        state.return_value = "complete"

        verify_publication_targets(self.targets)

        fetch.assert_called_once_with("aotools")
        state.assert_called_once_with(
            "aotools", [], "1.0.0", 0
        )

    @patch("publication_plan.fetch_package_files")
    def test_missing_verification(self, fetch):
        fetch.return_value = []

        with self.assertRaisesRegex(
            ValueError, "Publication verification failed"
        ):
            verify_publication_targets(self.targets)

    @patch("publication_plan.publication_state")
    @patch("publication_plan.fetch_package_files")
    def test_partial_verification(self, fetch, state):
        fetch.return_value = []
        state.side_effect = ValueError("Partial publication")

        with self.assertRaisesRegex(
            ValueError, "Partial publication"
        ):
            verify_publication_targets(self.targets)

    @patch("publication_plan.fetch_package_files")
    def test_verification_api_failure(self, fetch):
        fetch.side_effect = URLError("Network unavailable")

        with self.assertRaisesRegex(
            ValueError, "Network unavailable"
        ):
            verify_publication_targets(self.targets)

    @patch("publication_plan.fetch_package_files")
    def test_multiple_verification_failures(self, fetch):
        fetch.return_value = []

        targets = {
            **self.targets,
            "tools21cm": {
                "version": "2.4.3",
                "build_number": 0,
            },
        }

        with self.assertRaises(ValueError) as context:
            verify_publication_targets(targets)

        self.assertIn("aotools:", str(context.exception))
        self.assertIn("tools21cm:", str(context.exception))
        self.assertEqual(fetch.call_count, 2)

    @patch("publication_plan.fetch_package_files")
    def test_invalid_verification_metadata(self, fetch):
        with self.assertRaisesRegex(
            ValueError, "Invalid release build number"
        ):
            verify_publication_targets({
                "aotools": {
                    "version": "1.0.0",
                    "build_number": -1,
                },
            })

        fetch.assert_not_called()


class PublicationWorkflowTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        import yaml
        from pathlib import Path
        from publication_plan import PACKAGE_PLATFORMS

        root = Path(__file__).resolve().parents[3]
        path = root / ".github/workflows/publish_dependencies_main.yml"

        cls.workflow = yaml.safe_load(path.read_text())
        cls.jobs = cls.workflow["jobs"]
        cls.packages = set(PACKAGE_PLATFORMS)

    def test_all_managed_packages_have_independent_jobs(self):
        for prefix in ("validate-", "publish-"):
            with self.subTest(prefix=prefix):
                actual = {
                    name.removeprefix(prefix)
                    for name in self.jobs
                    if name.startswith(prefix)
                }

                self.assertEqual(actual, self.packages)

    def test_validation_requires_package_selection(self):
        for package in self.packages:
            with self.subTest(package=package):
                job = self.jobs[f"validate-{package}"]

                self.assertIn(
                    f"fromJSON(needs.plan.outputs.targets)['{package}'] != null",
                    job["if"],
                )

                self.assertFalse(job["with"]["publish"])
                self.assertNotIn("secrets", job)

    def test_publication_requires_successful_validation(self):
        for package in self.packages:
            with self.subTest(package=package):
                job = self.jobs[f"publish-{package}"]

                self.assertEqual(
                    set(job["needs"]),
                    {"plan", f"validate-{package}"},
                )

                self.assertEqual(
                    job["if"],
                    f"needs.validate-{package}.result == 'success'",
                )

                self.assertTrue(job["with"]["publish"])

    def test_upstream_publication_ordering(self):
        from publication_plan import PUBLICATION_UPSTREAMS

        for package, upstreams in PUBLICATION_UPSTREAMS.items():
            job = self.jobs[f"validate-{package}"]

            self.assertEqual(
                set(job["needs"]),
                {"plan"} | {
                    f"publish-{upstream}"
                    for upstream in upstreams
                },
            )

            for upstream in upstreams:
                with self.subTest(package=package, upstream=upstream):
                    condition = (
                        f"(needs.publish-{upstream}.result == 'success' || "
                        f"(needs.publish-{upstream}.result == 'skipped' && "
                        f"fromJSON(needs.plan.outputs.targets)['{upstream}'] == null))"
                    )

                    self.assertIn(condition, job["if"])

    def test_verification_covers_all_publications(self):
        job = self.jobs["verify-publication"]

        self.assertEqual(
            set(job["needs"]),
            {"plan"} | {
                f"publish-{package}"
                for package in self.packages
            },
        )

        self.assertIn("always()", job["if"])
        self.assertIn("!cancelled()", job["if"])
        self.assertIn("needs.plan.result == 'success'", job["if"])
        self.assertIn("needs.plan.outputs.targets != '{}'", job["if"])
        self.assertNotIn("secrets", job)


if __name__ == "__main__":
    unittest.main()
