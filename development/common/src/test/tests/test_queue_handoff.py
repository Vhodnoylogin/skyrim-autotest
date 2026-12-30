"""Exercise the real FIFO, transitions and guarded profile switch with synthetic processes."""

from contextlib import closing, nullcontext, redirect_stdout, redirect_stderr
from http.server import BaseHTTPRequestHandler, HTTPServer
import os
import threading
from io import StringIO
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from skyrim_autotest import dashboard, launch_target, native, queue_handoff, queue_manager


class Handoff(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.db = self.root / 'launch queue.sqlite3'
        self.games = self.root / 'games'
        self.games.mkdir()
        for name in launch_target.GAME.values():
            (self.games / name).touch()
        self.mo2 = self.root / 'MO2 VR Test'
        self.other = self.root / 'MO2 VR'
        for path in self.mo2, self.other:
            path.mkdir()
            (path / 'ModOrganizer.exe').touch()
            (path / 'mods').mkdir()
            for p in ['First', 'Next']:
                (path / 'profiles' / p).mkdir(parents=True)
            (path / 'ModOrganizer.ini').write_text('[General]\ngamePath=@ByteArray(' + str(self.games) + ')\n')
        self.ident = {}
        self.system = self.root / 'SteamVR'
        self.version = self.enterContext(patch.object(launch_target, 'game_version', return_value='1.4.15.0'))
        self.enterContext(patch.object(dashboard, 'exclusive_session', nullcontext))
        self.enterContext(patch.object(queue_handoff, 'ticks', return_value=100))
        self.enterContext(patch.object(queue_handoff, '_registered', return_value=self.system))
        self.enterContext(patch.object(native, 'processes', side_effect=self.processes))
        self.enterContext(patch.object(native, 'identity', side_effect=self.ident.get))
        self.alive = self.enterContext(patch.object(native, 'alive', side_effect=lambda r: self.ident.get(r['pid']) == r))
        self.modules = self.enterContext(patch.object(native, 'modules', return_value=[str(self.system / 'driver_oculus.dll')]))
        self.download = dict(seq=1, state='idle', closeBlocked=False, instanceId='a'*64, serverBootId='b'*32)
        self.enterContext(patch.object(dashboard.mo2_downloads, 'snapshot', side_effect=lambda ident: dict(self.download)))
        self.enterContext(patch.object(dashboard.mo2_downloads, 'current', return_value=[]))
        self.profile = 'First'
        self.bridge = dict(mo2Pid=8, mutation=None, profilesPath=str(self.mo2 / 'profiles'),
                           instanceId='a'*64, serverBootId='b'*32,
                           capabilities=dict(guardedMO2Close=True, profiles=dict(profileSelect='nativeQt'),
                                             research=dict(available=True)))
        self.ping = dict(game='SkyrimVR', modsPath=str(self.mo2 / 'mods'), ok=True, busyKnown=True, busy=None)
        self.procs = dict(serverBootId='b'*32, running=0, busy=None, launchedByMO2=[])
        self.job = dict(terminal=True, state='idle')
        self.post = []
        self.call = self.enterContext(patch.object(queue_manager, '_call', side_effect=self.serve))

    def serve(self, config, ident, route, body=None):
        if route == 'profiles/select':
            self.post.append(body)
            self.assertEqual(body['expectedInstance'], self.bridge['instanceId'])
            self.assertEqual(body['expectedServerBootId'], self.bridge['serverBootId'])
            self.assertEqual(body['expectedProfile'], self.profile)
            old, self.profile = self.profile, body['profile']
            return dict(applied=True, before=old, current=self.profile)
        if route == 'ping':
            return dict(self.ping, profile=self.profile)
        if route == 'session?include=ping':
            return self.bridge
        if route == 'procs':
            return self.procs
        if route == 'research/status?select=summary':
            return self.job
        self.fail(route)

    def processes(self):
        return [dict(pid=4, name='System')] + [dict(pid=p, name=Path(v['path']).name) for p,v in self.ident.items()]

    def add(self, pid, path, birth=110):
        self.ident[pid] = dict(pid=pid, birth=birth, path=str(path))

    def headset(self, birth=110):
        for pid, name in enumerate(sorted(queue_handoff.CORE), 15):
            self.add(pid, self.system / queue_handoff.IMAGES[name][0], birth)

    def op(self, number, action, **kw):
        return dashboard.short_call(self.db, action, token=f'{number:032x}', **kw)

    def enqueue(self, number, manager=None, mode=None, edition='vr', profile='Next'):
        return self.op(number, 'request', requester='test', build='release', edition=edition, mo2=manager,
                       profile=profile if manager else None, vr_mode=mode)

    def start(self, *, mode=None, edition='vr', second=True):
        self.enqueue(1, self.mo2, mode, edition, profile='First')
        self.assertTrue(self.op(1, 'acquire')['canLaunch'])
        if second:
            self.enqueue(2, self.mo2, mode, edition)

    def finish(self, **kwargs):
        return self.op(1, 'release', restored=True, **kwargs)

    def test_both_pass_only_to_adjacent_holder_once_with_one_profile_change(self):
        self.start()
        self.add(8, self.mo2 / 'ModOrganizer.exe')
        self.headset()
        self.assertFalse(self.op(2, 'acquire')['canLaunch'])
        row = self.op(1, 'status')
        self.assertEqual(row['target']['gameVersion'], '1.4.15.0')
        self.assertTrue(row['handoff']['mo2'] and row['handoff']['steamVR'])
        self.assertIn(str(self.mo2), dashboard.render([row]))
        self.assertNotIn('token', json.dumps(row).lower())
        self.assertRaisesRegex(ValueError, 'restored', self.op, 1, 'release')
        self.assertEqual(self.finish()['transferred'], ['mo2', 'steamVR'])
        self.assertFalse(self.post)
        accepted = self.op(2, 'acquire')
        self.assertTrue(accepted['canLaunch'], accepted)
        self.assertEqual(accepted['reuse']['mo2']['profile'], 'Next')
        self.assertEqual(accepted['reuse']['steamVR']['mode'], 'hardware')
        self.assertEqual(self.op(1, 'status')['status'], 'closed')
        self.assertFalse(self.op(2, 'acquire')['canLaunch'])
        self.assertEqual(len(self.post), 1)
        self.assertEqual(self.op(2, 'release', restored=True)['status'], 'acquired')
        self.ident.clear()
        self.assertEqual(self.op(2, 'release', restored=True)['status'], 'closed')
        with closing(sqlite3.connect(self.db)) as db:
            self.assertFalse(db.execute('SELECT * FROM routes').fetchall())

    def test_second_mo2_only_passes_the_headset(self):
        self.start(second=False)
        self.enqueue(2, self.other)
        self.add(8, self.mo2 / 'ModOrganizer.exe')
        self.headset()
        blocked = self.finish()
        self.assertFalse(blocked['handoff']['mo2'])
        self.assertTrue(blocked['handoff']['steamVR'])
        self.assertEqual(blocked['status'], 'acquired')
        del self.ident[8]
        self.assertEqual(self.finish()['transferred'], ['steamVR'])
        self.assertTrue(self.op(2, 'acquire')['canLaunch'])
        self.assertFalse(self.call.called)

    def test_virtual_and_hardware_may_share_mo2_but_never_the_driver(self):
        self.start(second=False)
        self.enqueue(2, self.mo2, 'virtual')
        self.add(8, self.mo2 / 'ModOrganizer.exe')
        self.headset()
        self.assertEqual(self.finish()['status'], 'acquired')
        self.ident = {8: self.ident[8]}
        self.assertEqual(self.finish()['transferred'], ['mo2'])
        self.assertTrue(self.op(2, 'acquire')['canLaunch'])

    def test_virtual_driver_requires_exact_registered_path_and_same_mode(self):
        self.start(mode='virtual')
        self.headset()
        self.assertEqual(self.finish()['status'], 'acquired')
        self.modules.return_value = [str(self.root / 'driver_null.dll')]
        self.assertEqual(self.finish()['status'], 'acquired')
        self.modules.return_value = [str(self.system / 'drivers/null/bin/win64/driver_null.dll')]
        self.assertEqual(self.finish()['transferred'], ['steamVR'])
        self.modules.return_value = [str(self.system / 'driver_oculus.dll')]
        self.assertFalse(self.op(2, 'acquire')['canLaunch'])

    def test_still_playing_or_launching_never_passes(self):
        self.start()
        self.headset()
        for name in [*queue_handoff.GAME_NAMES, 'BridgeProbe.exe', 'vrstartup.exe', 'steamvr_room_setup.exe']:
            with self.subTest(name):
                self.add(44, self.games / name)
                self.assertEqual(self.finish()['status'], 'acquired')
                self.assertFalse(self.op(2,'acquire')['canLaunch'])
        self.assertFalse(self.post)

    def test_old_requests_other_editions_or_cancelled_next_cannot_skip_the_line(self):
        self.start(second=False)
        self.enqueue(2)
        self.enqueue(3, self.mo2, edition='se')
        self.enqueue(4, self.mo2)
        self.headset()
        self.assertEqual(self.finish()['status'], 'acquired')
        self.op(2,'cancel')
        self.assertEqual(self.finish()['status'], 'acquired')
        self.op(3,'cancel')
        self.assertEqual(self.finish()['transferred'], ['steamVR'])
        self.op(4,'cancel')
        self.enqueue(5, self.mo2)
        self.assertFalse(self.op(5,'acquire')['canLaunch'])

    def test_se_handoff_with_same_profile_sends_no_post(self):
        self.ping['game'] = 'SkyrimSE'
        self.start(edition='se', second=False)
        self.enqueue(2, self.mo2, edition='se', profile='First')
        self.add(8, self.mo2 / 'ModOrganizer.exe')
        self.assertEqual(self.finish()['transferred'], ['mo2'])
        self.assertTrue(self.op(2, 'acquire')['canLaunch'])
        self.assertFalse(self.post)

    def test_no_takeover_of_early_or_replaced_process(self):
        self.start()
        self.add(8, self.mo2 / 'ModOrganizer.exe', 12)
        self.assertEqual(self.finish()['status'], 'acquired')
        self.add(8, self.other / 'ModOrganizer.exe')
        self.assertEqual(self.finish()['status'], 'acquired')
        self.add(8, self.mo2 / 'ModOrganizer.exe')
        self.assertEqual(self.finish()['status'], 'closed')
        self.ident[8]['birth'] += 1
        self.assertFalse(self.op(2,'acquire')['canLaunch'])
        self.assertFalse(self.post)

    def test_owner_started_headset_requires_permission_no_unrelated_manager(self):
        self.headset(12)
        self.enqueue(1, self.mo2)
        self.enqueue(2, self.mo2)
        self.assertFalse(self.op(1,'acquire')['canLaunch'])
        self.add(8, self.mo2 / 'ModOrganizer.exe')
        self.assertFalse(self.op(1,'acquire',owner_vr=True)['canLaunch'])
        del self.ident[8]
        self.modules.return_value = [str(self.root / 'driver_null.dll')]
        self.assertFalse(self.op(1,'acquire',owner_vr=True)['canLaunch'])
        self.modules.return_value = [str(self.system / 'driver_oculus.dll')]
        self.assertTrue(self.op(1,'acquire',owner_vr=True)['canLaunch'])
        self.assertEqual(self.finish()['transferred'], ['steamVR'])

    def test_reject_stale_bridge_launch_download_research_close_and_replacement(self):
        self.start()
        self.add(8, self.mo2 / 'ModOrganizer.exe')
        for record, edits in [(self.bridge, dict(mo2Pid=9)), (self.bridge, dict(mutation={'op':'install'})),
                              (self.download, dict(closeBlocked=True)), (self.ping, dict(busyKnown=False)),
                              (self.procs, dict(running=1)), (self.job, dict(terminal=False)),
                              (self.bridge, dict(mo2ClosePending=True)), (self.ping, dict(game='SkyrimSE')),
                              (self.bridge, dict(serverBootId='c'*32)), (self.bridge, dict(instanceId='d'*64))]:
            with self.subTest(edits), patch.dict(record, edits):
                self.assertEqual(self.finish()['status'], 'acquired')
        self.assertEqual(self.finish()['status'], 'closed')
        self.profile = 'Third party'
        self.assertFalse(self.op(2,'acquire')['canLaunch'])
        self.assertFalse(self.post)

    def test_no_profile_replay_if_post_response_is_lost(self):
        self.start()
        self.add(8, self.mo2 / 'ModOrganizer.exe')
        self.assertEqual(self.finish()['status'], 'closed')
        def timeout(*args):
            response = self.serve(*args)
            if args[2] == 'profiles/select':
                raise TimeoutError('Lost response')
            return response
        self.call.side_effect = timeout
        result = self.op(2,'acquire')
        self.assertTrue(result['needsRestore'])
        self.assertFalse(result['canLaunch'])
        self.assertEqual(self.op(2,'status')['status'], 'acquired')
        self.assertTrue(self.op(2,'status')['retiringMO2'])
        self.assertFalse(self.op(2,'acquire')['canLaunch'])
        self.assertEqual(len(self.post),1)

    def test_retiring_manager_cannot_be_inherited_even_after_a_late_arrival(self):
        self.start(second=False)
        self.add(8, self.mo2 / 'ModOrganizer.exe')
        self.assertEqual(self.finish(closing_mo2=True)['status'], 'acquired')
        self.enqueue(2, self.mo2)
        self.assertEqual(self.finish()['status'], 'acquired')
        self.assertFalse(self.call.called)

    def test_cli_shows_version_and_instance_without_contacting_bridge(self):
        token = '1'*32
        with redirect_stdout(StringIO()) as out:
            self.assertEqual(dashboard.main(['--db', str(self.db), 'request', '--token', token,
                '--edition','se','--mo2',str(self.mo2),'--requester','self','--build','dev']),0)
            self.add(8, self.mo2 / 'ModOrganizer.exe')
            self.add(9, self.games / 'SkyrimSE.exe')
            self.assertEqual(dashboard.main(['--db', str(self.db),'list','--json']),0)
        self.assertNotIn(token, out.getvalue())
        live=json.loads(out.getvalue().splitlines()[-1])['running']
        self.assertEqual(live['managers'][0]['mo2'], str(self.mo2))
        self.assertEqual(live['games'][0]['gameVersion'], '1.4.15.0')
        self.assertFalse(self.call.called)

    def test_request_is_immutable_and_version_is_rechecked(self):
        self.start()
        with self.assertRaisesRegex(ValueError,'Conflicting launch target'):
            self.enqueue(2,self.other)
        self.headset()
        self.version.return_value='1.4.16.0'
        self.assertEqual(self.finish()['status'],'acquired')
        self.assertRaises(ValueError, self.enqueue, 3, self.mo2, profile='../invalid')

    def reusable(self):
        cfg, _ = launch_target.layout(self.mo2)
        return launch_target.managed(dict(cfg, game_edition='vr', reuse_test_profile=True), 'First', 'file')

    def test_managed_borrower_requires_the_same_session_and_a_verified_restore(self):
        self.start(second=False)
        self.add(8, self.mo2 / 'ModOrganizer.exe')
        self.headset()
        target = self.reusable()
        with redirect_stderr(StringIO()):
            row = dashboard.operate(self.db, 'post', id='managed', requester='runner',
                                    edition='vr', build='v', target=target)['request']
        self.assertEqual(row['position'],1)
        self.assertFalse(self.op(1, 'status')['handoff']['steamVR'])
        self.assertEqual(self.finish()['status'], 'acquired')
        self.ident = {8:self.ident[8]}
        self.assertEqual(self.finish()['transferred'],['mo2'])
        notice = (self.db, 'managed', 'runner')
        self.enqueue(4,self.mo2)
        info = dict(idleMO2=self.ident[8], originalBridgeProfile='First', bridgeSession=self.bridge)
        with dashboard.claim(notice, 'vr'):
            wrong = dict(info, originalBridgeProfile='Foreign')
            self.assertRaises(ValueError, dashboard.check_target, notice, target, wrong)
            dashboard.check_target(notice, target, info)
            state = dict(borrowedMO2=self.ident[8], preflight=info, restored=False)
            self.assertRaises(ValueError, dashboard.complete, notice, 'vr', state)
            self.assertEqual(self.op(4,'status')['position'],1)
            state['restored'] = True
            dashboard.complete(notice, 'vr', state)
        self.assertTrue(self.op(4,'acquire')['canLaunch'])
        self.assertEqual(self.profile, 'Next')

    def test_acquire_does_not_post_after_a_handoff_was_cancelled_or_replaced(self):
        self.start()
        self.add(8, self.mo2 / 'ModOrganizer.exe')
        def change(*args):
            result=self.serve(*args)
            if args[2] == 'procs':
                self.op(2,'cancel')
                self.enqueue(3,self.mo2)
            return result
        self.call.side_effect = change
        self.assertRaisesRegex(ValueError,'ticket changed', self.finish)
        self.assertFalse(self.post)
        self.assertEqual(self.op(1,'status')['status'],'acquired')
        self.assertFalse(self.op(3,'acquire')['canLaunch'])

    def test_same_manager_does_not_mean_permission_to_start_unrelated_game(self):
        self.start(second=False)
        self.enqueue(2, self.mo2, edition='se')
        self.add(8,self.mo2/'ModOrganizer.exe')
        self.assertEqual(self.finish()['status'],'acquired')
        self.assertFalse(self.call.called)

    def test_refuse_hidden_or_unstable_core_processes(self):
        self.start()
        self.headset()
        self.add(61,self.root/'vrwebhelper.exe')
        self.assertEqual(self.finish()['status'],'acquired')
        del self.ident[61]
        self.add(63,self.system/'bin/win64/vrserver.exe')
        self.assertEqual(self.finish()['status'],'acquired')
        del self.ident[63]
        del self.ident[15]
        self.assertEqual(self.finish()['status'],'acquired')

    def test_old_board_opens_without_a_migration_and_an_older_head_keeps_its_turn(self):
        first = self.enqueue(1)
        with closing(sqlite3.connect(self.db)) as db:
            self.assertIsNone(db.execute("SELECT 1 FROM sqlite_schema WHERE name='routes'").fetchone())
        self.enqueue(2, self.mo2)
        self.assertEqual(self.op(1,'status')['id'], first['id'])
        self.assertTrue(self.op(1,'acquire')['canLaunch'])
        self.headset()
        self.assertIn('busy',self.finish())
        self.assertFalse(self.op(2,'acquire')['canLaunch'])

    def test_typed_external_target_cannot_be_used_as_a_managed_claim(self):
        row = self.enqueue(1,self.mo2)
        with self.assertRaises(ValueError), dashboard.claim((self.db,row['id'],'test'),'vr'):
            self.fail('tokenless grant')
        with self.assertRaises(ValueError):
            dashboard.operate(self.db,'close',id=row['id'],requester='test')
        self.assertEqual(self.op(1, 'status')['status'], 'ready')


@unittest.skipUnless(os.name == 'nt', 'Windows loopback PID binding')
class LocalEndpoint(unittest.TestCase):
    def test_token_only_reaches_the_accepted_socket_of_the_exact_process(self):
        calls = []
        class Endpoint(BaseHTTPRequestHandler):
            def do_GET(self):
                calls.append((self.path, self.headers.get('X-Token')))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"ok":true}')
            def log_message(self, *args):
                pass

        with tempfile.TemporaryDirectory() as work, HTTPServer(('127.0.0.1', 0),Endpoint) as server:
            token = Path(work) / 'private'
            token.write_text('synthetic')
            cfg = dict(bridge_port=server.server_port, bridge_token=str(token))
            process = native.identity(os.getpid())
            worker = threading.Thread(target=server.serve_forever, args=(.05,), daemon=True)
            worker.start()
            try:
                with self.assertRaisesRegex(ValueError, 'does not belong'):
                    queue_manager._call(cfg,dict(process,pid=4),'session')
                self.assertEqual(calls,[])
                self.assertEqual(queue_manager._call(cfg,process,'session'), {'ok': True})
                self.assertEqual(calls,[('/session','synthetic')])
            finally:
                server.shutdown()
                worker.join(timeout=1)
