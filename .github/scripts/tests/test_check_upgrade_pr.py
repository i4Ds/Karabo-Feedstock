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
