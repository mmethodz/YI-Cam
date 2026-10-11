"""Release promotion changes defaults/guidance, never saved build verification."""
import copy
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import openyi_fw as fw
from releases import CATALOG, DEFAULT_PROFILE, describe
from workshop import HOME, read_profile


class ReleaseTests(unittest.TestCase):
    def test_release_catalogue_matches_exact_profiles_and_evidence(self):
        self.assertEqual(DEFAULT_PROFILE, 'ak3918e-local01-wifi01')
        self.assertEqual(CATALOG['profiles'][DEFAULT_PROFILE]['firmware_version'], '6.0.24.10_202610110001')
        for name, release in CATALOG['profiles'].items():
            with self.subTest(profile=name):
                profile = read_profile(name)
                self.assertEqual(release['firmware_version'], profile['target_version'])
                self.assertRegex(release['reference_update_sha256'], r'^[0-9a-f]{64}$')
                self.assertTrue((HOME / release['evidence']).is_file())

    def test_current_and_legacy_guidance_do_not_mutate_build_profiles(self):
        for name in (DEFAULT_PROFILE, 'ak3918e-local01', 'ak3918e-local02'):
            with self.subTest(profile=name):
                profile = read_profile(name); before = copy.deepcopy(profile)
                description = describe(profile)
                self.assertEqual(profile, before)
                if name == DEFAULT_PROFILE:
                    self.assertIn('recommended', description[0])
                    self.assertIn('motion detection and recording', description[1])
                elif name == 'ak3918e-local01':
                    self.assertIn('superseded', description[0])
                else:
                    self.assertEqual(description, (profile['label'], profile['qualification']))

    def test_mismatched_release_version_is_not_presented_as_recommended(self):
        profile = read_profile(DEFAULT_PROFILE)
        profile['target_version'] = 'different-image-version'
        with self.assertRaisesRegex(ValueError, 'version differ'):
            describe(profile)

    def test_cli_build_defaults_to_release_and_preserves_explicit_choices(self):
        with tempfile.TemporaryDirectory() as d:
            source, output = Path(d) / 'source.squashfs', Path(d) / 'build'
            for choice in (None, 'ak3918e-local01', 'ak3918e-local02'):
                argv = ['openyi_fw.py', '--build', str(source), '--output', str(output)]
                if choice: argv.extend(['--profile', choice])
                with self.subTest(choice=choice), patch.object(sys, 'argv', argv), \
                     patch.object(fw, 'engine') as engine, patch.object(fw, 'inspect') as inspect:
                    fw.main()
                    engine.assert_called_once_with('build', output.resolve(), source.resolve(), choice or DEFAULT_PROFILE)
                    inspect.assert_called_once_with(output.resolve())

    def test_interactive_enter_uses_release_default(self):
        with tempfile.TemporaryDirectory() as d, patch.object(fw, 'HOME', Path(d)), \
             patch('builtins.input', side_effect=['1', '', '', '', '0']), \
             patch.object(fw, 'engine') as engine, patch.object(fw, 'inspect'), \
             redirect_stdout(io.StringIO()) as output:
            fw.interactive()
            self.assertEqual(engine.call_args.args[0], 'build')
            self.assertEqual(engine.call_args.args[3], DEFAULT_PROFILE)
            self.assertIn('Recommended profile: ' + DEFAULT_PROFILE, output.getvalue())

    def test_inspection_verifies_before_showing_current_release_status(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d); output = root / 'build'; output.mkdir()
            (output / 'verification.json').write_text(json.dumps({
                'profile': DEFAULT_PROFILE, 'filesystem_bytes': 2826240,
                'capacity': 3100672, 'changed_files': ['bin/anyka_ipc', 'fw_version']}))
            (output / 'update.tar').write_bytes(b'fixture verified by mocked engine')
            profile_path = HOME / 'profiles' / (DEFAULT_PROFILE + '.json')
            profile_before = profile_path.read_bytes()
            with patch.object(fw, 'HOME', root), patch.object(fw, 'engine') as engine, \
                 redirect_stdout(io.StringIO()) as text:
                profile = fw.inspect(output)
                engine.assert_called_once_with('verify', output)
            self.assertIn('OpenYI firmware', text.getvalue())
            self.assertNotIn('not flashed', text.getvalue())
            self.assertEqual(profile['id'], DEFAULT_PROFILE)
            self.assertEqual(profile_path.read_bytes(), profile_before)
            with patch.object(fw, 'engine', side_effect=ValueError('verification failed')), \
                 redirect_stdout(io.StringIO()) as text:
                with self.assertRaisesRegex(ValueError, 'verification failed'):
                    fw.inspect(output)
            self.assertEqual(text.getvalue(), '')


if __name__ == '__main__':
    unittest.main()
