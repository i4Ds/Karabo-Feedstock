import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from resolve_release_versions import resolve

ROOT = Path(__file__).resolve().parents[3]


class TestReleaseVersions(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        (self.root / '.github').mkdir()
        shutil.copy(ROOT / '.github/dependency-scan.toml', self.root / '.github')
        for path in ROOT.glob('*/release.json'):
            (self.root / path.parent.name).mkdir()
            shutil.copy(path, self.root / path.parent.name)

    def test_all_managed_overrides(self):
        versions = resolve(self.root, '', '')
        self.assertEqual(len(versions), 16)
        self.assertEqual(versions['OSKAR_VERSION'], versions['OSKARPY_VERSION'])
        for name, version in versions.items():
            with self.subTest(name=name):
                self.assertEqual(resolve(self.root, name, ''), versions)
                self.assertEqual(resolve(self.root, name, version), versions)
                with self.assertRaisesRegex(ValueError, 'versionOverride does not match'):
                    resolve(self.root, name, '999.999.999')
        self.assertEqual(resolve(self.root, 'ARATMOSPY_VERSION', '1.0.0'), versions)

    def test_missing_and_invalid_metadata(self):
        path = self.root / 'finufft/release.json'
        path.unlink()
        with self.assertRaises(OSError):
            resolve(self.root, '', '')
        for value in ('bad json', '{}', '[]', '{"version": 2}', '{"version":"2.2"}'):
            path.write_text(value)
            with self.assertRaises(ValueError):
                resolve(self.root, '', '')

    def test_workflow_order_and_setup(self):
        workflow = yaml.safe_load((ROOT / '.github/workflows/build_base.yml').read_text())
        steps = workflow['jobs']['build_base']['steps']
        names = [step['name'] for step in steps]
        self.assertLess(names.index('Checkout repository'), names.index('Validate managed release versions'))
        self.assertLess(names.index('Validate managed release versions'), names.index('Install Conda'))
        setup = next(step for step in steps if step['name'] == 'Prepare Setup')['run']
        path = self.root / 'everybeam/release.json'
        data = json.loads(path.read_text())
        data['version'] = '9.8.7'
        path.write_text(json.dumps(data))
        versions = resolve(self.root, 'WSCLEAN_VERSION', '')
        for name, dev, override in [('WSCLEAN_VERSION', 'false', ''), ('WSCLEAN_VERSION', 'true', ''), ('ARATMOSPY_VERSION', 'false', '')]:
            envfile = self.root / 'env'
            output = self.root / 'output'
            envfile.write_text('')
            output.write_text('')
            env = dict(os.environ, **versions, MANAGED_VERSION_KEYS=' '.join(versions), BUILD_VERSION_NAME=name, BUILD_VERSION_OVERRIDE=override, BUILD_PACKAGE_VERSION_INPUT='$'+name, BUILD_NUMBER_INPUT='0', BUILD_DEV=dev, BUILD_DEV_DEPS='', BUILD_ENV_JSON='{"ARATMOSPY_VERSION":"1.0.0"}', ARATMOSPY_VERSION='1.0.0', GITHUB_ENV=str(envfile), GITHUB_OUTPUT=str(output))
            result = subprocess.run(['bash', '-e', '-c', setup], env=env, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('EVERYBEAM_VERSION_ALT=9.8.7', envfile.read_text())
            if name == 'WSCLEAN_VERSION':
                expected = versions[name] if dev == 'false' else versions[name].rsplit('.',1)[0]+'.dev'+versions[name].rsplit('.',1)[1]
                self.assertIn('version='+expected+'\n', output.read_text())
            else:
                self.assertIn('version=$ARATMOSPY_VERSION\n', output.read_text())
