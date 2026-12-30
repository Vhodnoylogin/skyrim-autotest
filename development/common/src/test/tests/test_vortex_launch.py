import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from skyrim_autotest import vortex_launch as launch


class LaunchTest(unittest.TestCase):
    def test_profile(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp).resolve()
            rel='SKSE/Plugins/devbench.dll'
            dll=root/'Data'/rel
            dll.parent.mkdir(parents=True)
            dll.write_bytes(b'test')
            for edition,game,name,loader,ini in (
                    ('vr','skyrimvr','Skyrim VR','sksevr_loader.exe','SkyrimVR.ini'),
                    ('se','skyrimse','Skyrim Special Edition','skse64_loader.exe','Skyrim.ini')):
                (root/loader).write_bytes(b'loader')
                settings=root/'My Games'/name
                settings.mkdir(parents=True)
                (root/name).mkdir()
                (root/name/'plugins.txt').write_bytes(b'')
                row=dict(type='',source='dev',rel=rel,sha256=hashlib.sha256(b'test').hexdigest())
                snap=dict(schema='skyrim-autotest/vortex-inspection/1',root=str(root),instance='a',
                          enabled=[dict(type='',source='dev')],files=[row],profile='one',game=game,plugins=[])
                with patch.object(launch,'_documents',return_value=root),patch.dict(os.environ,LOCALAPPDATA=str(root)):
                    def confirm():
                        return launch.confirm_profile(snap,edition,root,'one')
                    (settings/ini).write_text('[General]\nsLocalSavePath=Saves/')
                    with self.assertRaises(ValueError):
                        confirm()
                    (settings/ini).write_text('[General]\nsLocalSavePath=Saves/one/')
                    self.assertEqual(confirm()['verifiedFiles'],1)
                    saves=settings/'Saves/one'
                    saves.mkdir(parents=True)
                    (saves/'save.ess').write_bytes(b'original')
                    with self.assertRaises(ValueError):
                        confirm()

    def test_child(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            launch.publish(root/'spawned.json',dict(nonce='one',pid=11))
            child=dict(name='SkyrimVR.exe',parent=22,pid=12)
            state=dict(plugin='devbench',exe='SkyrimVR.exe',vr=True,pid=12,port=8921,version='1.44.0')
            with patch.object(launch.native,'processes',return_value=[child]), \
                    patch.object(launch.native,'identity',return_value=dict(pid=12,path=str(root/child['name']))), \
                    patch.object(launch.native,'alive',side_effect=[True,True,False]), \
                    patch.object(launch.transport,'request',side_effect=[dict(pid=12),state]) as request:
                with self.assertRaises(ValueError):
                    launch.observe(root,root,'vr',8921,'one')
                request.assert_not_called()
                child['parent']=11
                launch.observe(root,root,'vr',8921,'one')
                self.assertEqual(json.loads((root/'ready.json').read_bytes())['version'],'1.44.0')
