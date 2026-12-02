from contextlib import nullcontext
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from contract import candidate_tag, load_config, marketing_versions, validate_receipt, write_receipt
import release_names


REPOSITORY = 'tlolabs/example'
BUNDLE = 'com.example.app'
APP_CONFIG = {'bundles': {BUNDLE: {
    'zip': {'x86_64': 'App-{version}-intel.zip', 'universal': 'App-{tag}-universal.zip'},
    'dmg': {'arm64': 'App-{tag}-arm64.dmg'},
}}}


def receipt(extension='zip'):
    return {
        'source_repository': REPOSITORY,
        'source_tag': 'v1.2.3-beta.1',
        'source_commit': 'a' * 40,
        'bundle_id': BUNDLE,
        'candidate_sha256': 'b' * 64,
        'candidate_filename': f'candidate.{extension}',
        'original_filename': f'the local file (2).{extension}',
    }


class ReleaseNameTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.config_file = self.root / 'mac-release.json'
        self.config_file.write_text(json.dumps(APP_CONFIG), encoding='utf-8')
        self.zip = self.root / 'final.zip'
        self.dmg = self.root / 'final.dmg'
        self.zip.touch()
        self.dmg.touch()

    def test_config_binds_bundle_format_and_repository(self):
        config = load_config(self.config_file)
        original = receipt()
        self.assertEqual(validate_receipt(original, repository=REPOSITORY, config=config), original)
        output = self.root / 'receipt.json'
        write_receipt(output, original)
        self.assertEqual(json.loads(output.read_text(encoding='utf-8')), original)
        self.assertEqual(candidate_tag(original), candidate_tag(json.loads(output.read_text())))
        with self.assertRaisesRegex(ValueError, 'source repository'):
            validate_receipt(original, repository='tlolabs/another-example', config=config)
        with self.assertRaisesRegex(ValueError, 'not registered'):
            validate_receipt(dict(original, bundle_id='com.example.other'), repository=REPOSITORY, config=config)
        only_zip = {'bundles': {BUNDLE: {'zip': {'x86_64': 'App.zip'}}}}
        with self.assertRaisesRegex(ValueError, 'not registered'):
            validate_receipt(receipt('dmg'), repository=REPOSITORY, config=only_zip)

    def test_config_rejects_ambiguous_keys_and_unsafe_filename_templates(self):
        self.config_file.write_text('{"bundles": {}, "bundles": {}}', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'Duplicate key'):
            load_config(self.config_file)
        for template in ('../App.zip', 'More Than One.zip', 'App-{commit}.zip', 'App-{tag!r}.zip', 'App.dmg'):
            with self.subTest(template=template), self.assertRaises(ValueError):
                layout = {'bundles': {BUNDLE: {'zip': {'arm64': template}}}}
                self.config_file.write_text(json.dumps(layout), encoding='utf-8')
                load_config(self.config_file)

    def test_naming_uses_actual_architecture_and_tag_and_keeps_the_format(self):
        config = load_config(self.config_file)
        cases = [
            (self.zip, receipt(), 'x86_64', 'App-1.2.3-beta.1-intel.zip'),
            (self.zip, receipt(), 'universal', 'App-v1.2.3-beta.1-universal.zip'),
            (self.dmg, receipt('dmg'), 'arm64', 'App-v1.2.3-beta.1-arm64.dmg'),
        ]
        with (patch.object(release_names, 'extract_zip'),
              patch.object(release_names, 'mount_image', return_value=nullcontext(self.root)),
              patch.object(release_names, 'app_architecture') as actual):
            for packaged, handoff, architecture, expected in cases:
                with self.subTest(expected=expected):
                    actual.return_value = architecture
                    self.assertEqual(release_names.release_name(packaged, handoff, config), expected)
                    self.assertEqual(actual.call_args.args[1:], (BUNDLE, ('1.2.3', '1.2.3-beta.1')))

    def test_marketing_versions_allow_only_exact_tag_derivatives(self):
        self.assertEqual(marketing_versions('v1.2.3'), ('1.2.3',))
        self.assertEqual(marketing_versions('v1.2.3-beta.1'), ('1.2.3', '1.2.3-beta.1'))
        with self.assertRaises(ValueError):
            marketing_versions('v1.2.3-beta.01')

    def test_rejects_an_unconfigured_architecture_or_different_format(self):
        config = load_config(self.config_file)
        with patch.object(release_names, 'extract_zip'), patch.object(release_names, 'app_architecture', return_value='arm64'):
            with self.assertRaisesRegex(ValueError, 'configured arm64'):
                release_names.release_name(self.zip, receipt(), config)
            with self.assertRaisesRegex(ValueError, 'format does not match'):
                release_names.release_name(self.dmg, receipt(), config)

    def test_architecture_comes_from_the_real_executable_path(self):
        executable = self.root / 'binary'
        result = subprocess.CompletedProcess([], 0, b'x86_64 arm64\n', b'')
        with (patch.object(release_names, 'app_identity', return_value=(self.root, executable)),
              patch.object(release_names, 'native', return_value=result) as run):
            self.assertEqual(release_names.app_architecture(self.root, BUNDLE, ('1.2.3',)), 'universal')
            run.assert_called_once_with('/usr/bin/lipo', '-archs', str(executable), capture=True)
            result.stdout = b'arm64e\n'
            with self.assertRaisesRegex(ValueError, 'architecture'):
                release_names.app_architecture(self.root, BUNDLE, ('1.2.3',))


if __name__ == '__main__':
    unittest.main()
