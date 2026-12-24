"""Check SE photography module composition at scenario admission."""

import unittest

from skyrim_autotest import editions
from test_se_photography import policy_fixture


FRAME = {'tool': 'platform', 'args': {'operation': 'object.perform',
                                     'request': {'action': 'frame_fixture_actor'}}}
CAPTURE = {'tool': 'platform', 'args': {'operation': 'object.perform',
                                       'request': {'action': 'capture_fixture_photo', 'photoId': 'baseline'}}}
INSPECT = {'tool': 'inspect', 'args': {'kind': 'fixture_readback'}}


class SEPhotographyPinTests(unittest.TestCase):
    def setUp(self):
        self.policy = policy_fixture()
        self.configuration = {'game_edition': 'se', 'staged_plugins': [],
                              'photography': {'captureProvider': 'synthetic', 'maximumPhotos': 2,
                                              'distanceGameUnits': 500, 'seReadback': self.policy}}

    def stage(self, destination, sha256):
        self.configuration['staged_plugins'] = [{'destination': destination, 'sha256': sha256,
                                                 'source': 'synthetic.dll'}]

    def require_inspect(self, modules):
        self.configuration['inspect_dependencies'] = {'fixture_readback': {
            'inputSchemaSha256': 'f' * 64, 'modules': modules,
            'probe': {'args': {}, 'equals': {'available': True}}}}

    def validate(self, *steps):
        editions.validate_scenario(self.configuration, {'steps': list(steps)}, 'none', 'devbench')

    def test_selected_photography_requires_matching_staged_host_and_observers(self):
        for basename in ('deVBench.dll', 'AutotestSEPhotographyObserver.dll', 'worldObserver.dll'):
            with self.subTest(basename=basename):
                self.stage('skse\\Plugins\\' + basename, 'e' * 64)
                with self.assertRaisesRegex(ValueError, 'Staged DLL SHA-256 conflicts with the SE photography'):
                    self.validate(FRAME)

    def test_matching_pins_are_accepted_without_requiring_every_provider_to_be_staged(self):
        self.stage('SKSE/Plugins/dEvBeNcH.dll', self.policy['devbenchSha256'])
        observer = self.policy['observer']['providerModule']
        self.require_inspect({'devbench.dll': self.policy['devbenchSha256'],
                              observer['basename']: observer['sha256']})
        self.validate(INSPECT, FRAME, CAPTURE)

    def test_conflicting_pinned_inspect_image_is_refused_without_any_stage(self):
        self.require_inspect({'devbench.dll': 'e' * 64})
        with self.assertRaisesRegex(ValueError, r'Inspect dependency fixture_readback.*devbench\.dll'):
            self.validate(INSPECT, FRAME)
        self.validate(INSPECT)

    def test_same_basename_cannot_match_two_digests_in_photography(self):
        provider = self.policy['observer']['providerModule']
        provider['basename'] = 'devbench.dll'
        with self.assertRaisesRegex(ValueError, r'Conflicting SE photography.*devbench\.dll'):
            self.validate(FRAME)
        provider['sha256'] = self.policy['devbenchSha256']
        self.validate(FRAME)

    def test_capture_policy_is_checked_only_when_capture_is_declared(self):
        self.stage('SKSE/Plugins/Capture.dll', 'e' * 64)
        self.validate(FRAME)
        with self.assertRaisesRegex(ValueError, r'Staged DLL SHA-256.*Capture\.dll'):
            self.validate(FRAME, CAPTURE)

    def test_similarly_named_file_outside_skse_plugin_root_is_ignored(self):
        self.stage('Documentation/DevBench.dll', 'e' * 64)
        self.validate(FRAME)
