import hashlib
import json
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import dependency_scan as scanner
import validation_artifacts as artifacts


class ValidationArtifactsTests(unittest.TestCase):
    def test_runner_selection(self):
        self.assertEqual(artifacts.artifact_pattern(["ska-telmodel", "ska-sdp-func"], "ubuntu-24.04-arm"),
                         "{validation-ska-telmodel-ubuntu-latest,validation-ska-sdp-func-ubuntu-24.04-arm}")
        self.assertEqual(artifacts.artifact_pattern([], "ubuntu-latest"), "")

    def test_legacy_input(self):
        self.assertEqual(artifacts.packages("", "oskar"), ["oskar"])
        with self.assertRaises(ValueError):
            artifacts.packages('["oskar"]', "oskar")

    def test_release_and_architecture(self):
        root = Path(__file__).resolve().parents[3]
        versions = artifacts.expected_versions(root, ["oskar", "ska-telmodel"])
        self.assertEqual(versions["oskar"], json.loads((root / "oskar/release.json").read_text())["version"])
        with tempfile.TemporaryDirectory() as tmp:
            channel = Path(tmp)
            (channel / "linux-64").mkdir()
            (channel / "linux-64/everybeam-0.8.0-0.conda").touch()
            with self.assertRaises(ValueError):
                artifacts.archives(channel, "everybeam", "linux-64", "0.9.1")
            with self.assertRaises(ValueError):
                artifacts.archives(channel, "everybeam", "linux-aarch64", "0.8.0")
            self.assertEqual(len(artifacts.archives(channel, "everybeam", "linux-64", "0.8.0")), 1)

    def test_invalid_inputs(self):
        for raw in ('"everybeam"', '["unknown"]', '["everybeam","everybeam"]', '[1]'):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                artifacts.packages(raw)

    def test_graph_validation(self):
        root = Path(__file__).resolve().parents[3]
        registry = scanner.load_registry(root / ".github/dependency-scan.toml")
        node = next(d for d in registry.dependencies if d.id == "everybeam")
        for edges in (("everybeam",), ("missing",), ("wsclean", "wsclean")):
            with self.subTest(edges=edges), self.assertRaises(scanner.ScanError):
                scanner.validate_downstream([replace(d, downstream=edges) if d == node else d for d in registry.dependencies])
        affected = {n: True for n in ("ska-telmodel", "ska-sdp-datamodels", "ska-sdp-func", "ska-sdp-func-python")}
        self.assertEqual(set(json.loads(artifacts.artifact_lists(registry, affected)["ska_sdp_func_python_artifacts"])),
                         {"ska-telmodel", "ska-sdp-datamodels", "ska-sdp-func"})
        self.assertEqual(artifacts.artifact_lists(registry, {})["ska_sdp_func_python_artifacts"], "")

    def test_missing_and_wrong_artifact(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with self.assertRaises(ValueError):
                artifacts.archives(root, "ska-telmodel", "linux-64")
            (root / "noarch").mkdir()
            archive = root / "noarch/ska-telmodel-1.0.0-0.conda"
            archive.write_bytes(b"example")
            (root / "conda-meta").mkdir()
            record = {"name": "ska-telmodel", "version": "1.0.0", "fn": archive.name,
                      "subdir": "noarch", "sha256": hashlib.sha256(b"example").hexdigest()}
            path = root / "conda-meta/record.json"
            path.write_text(json.dumps(record))
            artifacts.verify(root, root, ["ska-telmodel"], "linux-64", {"ska-telmodel": "1.0.0"})
            with self.assertRaises(ValueError):
                artifacts.verify(root, root, ["ska-telmodel"], "linux-64", {"ska-telmodel": "2.0.0"})
            record["sha256"] = "wrong"
            path.write_text(json.dumps(record))
            with self.assertRaises(ValueError):
                artifacts.verify(root, root, ["ska-telmodel"], "linux-64")
