import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from skyrim_autotest import vortex_launch as launch


EMPTY=dict(count=0,plugins=[],lightCount=0,lightPlugins=[])


class LaunchTest(unittest.TestCase):
    def test_runtime_order(self):
        mods=dict(plugins=[dict(name='Skyrim.esm'),dict(name='A.esp'),dict(name='B.esp')],
                  count=3,lightPlugins=[dict(name='x.esl')],lightCount=1)
        launch.check_order(mods,['a.esp','x.esl','b.esp'])
        for order in [['b.esp','a.esp'],['missing.esp']]:
            with self.assertRaises(ValueError):
                launch.check_order(mods,order)
        with self.assertRaises(ValueError):
            launch.check_order(dict(mods,count=4),[])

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
            (root/'spawned.json.ready').touch()
            child=dict(name='SkyrimVR.exe',parent=22,pid=12)
            state=dict(plugin='devbench',exe='SkyrimVR.exe',vr=True,pid=12,port=8921,version='1.44.0')
            with patch.object(launch.native,'processes',return_value=[child]), \
                    patch.object(launch.native,'identity',return_value=dict(pid=12,path=str(root/child['name']))), \
                    patch.object(launch.native,'alive',side_effect=[True,True,True,False]), \
                    patch.object(launch.transport,'request',side_effect=[dict(pid=12),state,dict(pid=12),EMPTY]) as request:
                with self.assertRaises(ValueError):
                    launch.observe(root,root,'vr',8921,'one',[])
                request.assert_not_called()
                child['parent']=11
                launch.observe(root,root,'vr',8921,'one',[])
                self.assertEqual(json.loads((root/'ready.json').read_bytes())['version'],'1.44.0')

    def test_launch_session(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        import subprocess
        original_wait=launch.wait_json
        def bounded(path,end):
            return original_wait(path,min(end,launch.time.monotonic()+12))
        script=Path(__file__).resolve().parents[4]/'plugins/vortex/src/main/launch.js'
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp).resolve()
            loader=root/'skse64_loader.exe'
            loader.write_bytes(b'fixture')
            inventory=root/'inventory.json'
            inventory.write_text(json.dumps(dict(root=str(root),game='skyrimse',instance='test',profile='one')))
            session=root/'session'
            args=SimpleNamespace(session=session,game=root,edition='se',profile='one',inventory=inventory,port=8920)
            js="""
                const fs=require('node:fs'),path=require('node:path');
                const [script,folder,file]=process.argv.slice(1);
                const snapshot=JSON.parse(fs.readFileSync(file));
                const profile={id:'one',gameId:'skyrimse',name:'Autotest - private',
                    features:{local_game_settings:true,local_saves:true}};
                const api={store:{getState:()=>({})},runExecutable:async (exe,args,opts)=>{
                    if(exe!==path.join(snapshot.root,'skse64_loader.exe')) throw Error('loader');
                    opts.onSpawned(42);
                }};
                let ticks=0;
                const timer=setInterval(()=>{
                    if(++ticks>500) process.exit(2);
                    if(!fs.existsSync(path.join(folder,'request.json'))) return;
                    clearInterval(timer);
                    require(script).launch(api,{selectors:{activeProfile:()=>profile}},folder,
                        async()=>snapshot).catch(e=>{console.error(e);process.exit(1);});
                },20);
            """
            queue=Mock()
            queue.short_call.side_effect=[{},dict(status='ready'),dict(canLaunch=True),dict(status='closed')]
            state=dict(plugin='devbench',exe='SkyrimSE.exe',vr=False,pid=44,port=8920,version='1.44.0')
            with patch.object(launch,'confirm_profile',return_value={'verifiedFiles':1,'explicitPlugins':[]}), \
                    patch.object(launch.queue_client,'detect',return_value=True), \
                    patch.object(launch.queue_client,'bind',return_value=queue), \
                    patch.object(launch.native,'processes',side_effect=[[],[dict(name='SkyrimSE.exe',parent=42,pid=44)]]), \
                    patch.object(launch.native,'identity',return_value=dict(pid=44,path=str(root/'SkyrimSE.exe'))), \
                    patch.object(launch.native,'alive',side_effect=[True,True,True,True,False]), \
                    patch.object(launch.transport,'request',side_effect=[
                        dict(pid=44),launch.transport.HTTPResponseError(
                            504,'api/tool/inspect','queued task abandoned before entry'),
                        dict(pid=44),state,dict(pid=44),EMPTY]), \
                    patch.object(launch,'wait_json',side_effect=bounded), \
                    subprocess.Popen(['node','-e',js,str(script),str(session),str(inventory)]) as host:
                launch.run(args)
                self.assertEqual(host.wait(timeout=5),0)
            self.assertEqual([c.args[1] for c in queue.short_call.call_args_list],['request','status','acquire','release'])
            self.assertTrue(queue.short_call.call_args.kwargs['restored'])
            self.assertTrue((session/'finished.json').exists())
