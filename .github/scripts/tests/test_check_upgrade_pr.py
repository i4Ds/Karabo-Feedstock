import sys
import unittest
from pathlib import Path
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from check_upgrade_pr import check_upgrade_pr
from dependency_scan import GitHubApiError, ScanError


class UpgradePRTests(unittest.TestCase):
    def setUp(self):
        self.client = Mock(repository="i4Ds/Karabo-Feedstock")

    def check(self):
        return check_upgrade_pr(self.client, "ska-sdp-func", "2.0.0", 123)

    def pr(self, ref):
        return {"head": {"ref": ref, "repo": {"full_name": self.client.repository}},
                "base": {"ref": "main"}}

    def test_new_candidate(self):
        self.client._request.side_effect = [[], GitHubApiError(404, "missing")]
        self.assertEqual(self.check(), "create")

    def test_existing_pr(self):
        self.client._request.return_value = [self.pr("automation/ska-sdp-func-2.0.0-issue-123")]
        self.assertEqual(self.check(), "skip")
        self.assertEqual(self.client._request.call_count, 1)

    def test_conflicting_pr(self):
        self.client._request.return_value = [self.pr("automation/ska-sdp-func-2.1.0-issue-124")]
        with self.assertRaises(ScanError):
            self.check()

    def test_overlapping_dependency(self):
        self.client._request.side_effect = [[self.pr("automation/ska-sdp-func-python-2.0.0-issue-123")], GitHubApiError(404, "missing")]
        self.assertEqual(self.check(), "create")

    def test_existing_branch(self):
        self.client._request.side_effect = [[], {"ref": "existing"}]
        with self.assertRaises(ScanError):
            self.check()

    def test_api_failure(self):
        self.client._request.side_effect = [[], GitHubApiError(403, "denied")]
        with self.assertRaises(GitHubApiError):
            self.check()

    def test_invalid_response(self):
        self.client._request.return_value = {}
        with self.assertRaises(ScanError):
            self.check()

    def test_conflict_on_second_page(self):
        unrelated = self.pr("feature/unrelated")
        self.client._request.side_effect = [[unrelated] * 100, [self.pr("automation/ska-sdp-func-2.1.0-issue-124")]]
        with self.assertRaises(ScanError):
            self.check()


class CoordinatedUpgradePRTests(unittest.TestCase):
    setUp = UpgradePRTests.setUp
    pr = UpgradePRTests.pr

    def test_everybeam_blocked_by_wsclean_pr(self):
        self.client._request.return_value = [
            self.pr("automation/wsclean-3.8.0-issue-124")
        ]

        with self.assertRaises(ScanError):
            check_upgrade_pr(
                self.client, "everybeam", "0.9.1", 123
            )

    def test_wsclean_blocked_by_everybeam_pr(self):
        self.client._request.return_value = [
            self.pr("automation/everybeam-0.9.1-issue-123")
        ]

        with self.assertRaises(ScanError):
            check_upgrade_pr(
                self.client, "wsclean", "3.8.0", 124
            )

    def test_same_everybeam_candidate_is_skipped(self):
        self.client._request.return_value = [
            self.pr("automation/everybeam-0.9.1-issue-123")
        ]

        self.assertEqual(
            check_upgrade_pr(
                self.client, "everybeam", "0.9.1", 123
            ),
            "skip",
        )

    def test_unrelated_dependency_is_allowed(self):
        self.client._request.side_effect = [
            [self.pr("automation/finufft-2.5.1-issue-125")],
            GitHubApiError(404, "missing"),
        ]

        self.assertEqual(
            check_upgrade_pr(
                self.client, "everybeam", "0.9.1", 123
            ),
            "create",
        )

    def test_existing_candidate_with_downstream_conflict(self):
        self.client._request.return_value = [
            self.pr("automation/everybeam-0.9.1-issue-123"),
            self.pr("automation/wsclean-3.8.0-issue-124"),
        ]

        with self.assertRaises(ScanError):
            check_upgrade_pr(
                self.client, "everybeam", "0.9.1", 123
            )

    def test_downstream_conflict_on_second_page(self):
        unrelated = self.pr("feature/unrelated")

        self.client._request.side_effect = [
            [unrelated] * 100,
            [self.pr("automation/wsclean-3.8.0-issue-124")],
        ]

        with self.assertRaises(ScanError):
            check_upgrade_pr(
                self.client, "everybeam", "0.9.1", 123
            )
