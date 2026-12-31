import json
import unittest
from unittest.mock import Mock, patch
from skyrim_autotest import vortex_scenario as scenario

class ScenarioTests(unittest.TestCase):
    def plan(self, **changes):
        step=dict(name='Room', tool='inspect',args={'kind':'scene'},
                  **{'assert':[dict(path='playerLoaded',equals=True)]})
        step.update(changes)
        path=Mock()
        path.read_bytes.return_value=json.dumps(dict(schemaVersion=1,cell='QASmoke',
                                                     requireSaveCustody=True,steps=[step]))
        return scenario.read(path)

    def test_reject_mutation(self):
        for change in [dict(tool='console'),dict(args={'kind':'draws','reset':True}),{'assert':[]}]:
            with self.assertRaises(ValueError):
                self.plan(**change)

    @patch('time.sleep')
    def test_checks(self,sleep):
        menus=dict(messageBoxOpen=False,openMenus=[])
        for loaded in (True,False):
            tool=Mock(side_effect=[menus,menus,{},dict(playerLoaded=True,cell={'formId':'0x00032AE7'}),
                                   dict(playerLoaded=loaded)])
            report=scenario.execute(self.plan(),tool)
            self.assertEqual(report['passed'],loaded)
            self.assertEqual(tool.call_count,5)

    def test_refuse_modal(self):
        tool=Mock(return_value=dict(messageBoxOpen=True))
        with self.assertRaises(RuntimeError):
            scenario.execute(self.plan(),tool)
        self.assertEqual(tool.call_count,1)
