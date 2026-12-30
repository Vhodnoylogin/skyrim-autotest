import hashlib
import tempfile
import unittest
from pathlib import Path

from skyrim_autotest.vortex_inspect import verify


class InventoryTest(unittest.TestCase):
    def test_inventory(self):
        with tempfile.TemporaryDirectory() as work:
            game = Path(work).resolve()
            (game/'Data').mkdir()
            target = game/'Data/mod.esp'
            target.write_bytes(b'abc')
            plugins = game/'plugins.txt'
            plugins.write_text('*Mod.esp',encoding='utf8')
            item = dict(type='', source='a', rel='mod.esp', sha256=hashlib.sha256(b'abc').hexdigest())
            snap = dict(schema='skyrim-autotest/vortex-inspection/1', root=str(game),
                        instance='test', enabled=[dict(type='', source='a')], files=[item],
                        profile='temporary', game='skyrimse', plugins=[dict(index=5,name='mod.esp')])
            def check(**updates):
                return verify({**snap, **updates}, game, 'se', 'temporary', plugins)
            self.assertEqual(check()['verifiedFiles'], 1)
            self.assertFalse(check()['launchChecked'])
            for rel in ('../outside','C:abc','/absolute','NUL','mod.esp:foo','mod.esp.'):
                with self.assertRaises(ValueError):
                    check(files=[dict(item, rel=rel)])
            for changes in (dict(game='skyrimvr'),dict(profile='other'),dict(files=[]),
                            dict(files=[item,item]),dict(files=[dict(item,type='root')])):
                with self.assertRaises(ValueError):
                    check(**changes)
            with self.assertRaises(ValueError):
                check(plugins=[])
            target.write_bytes(b'wrong')
            with self.assertRaises(ValueError):
                check()
