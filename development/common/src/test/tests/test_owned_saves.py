import json
import os
from pathlib import Path
import tempfile
import unittest
import hashlib
from unittest.mock import patch
from skyrim_autotest import owned_saves, platform
from skyrim_autotest.platform_mapping import operations


class Backend:
    def __init__(self, root):
        class Session: pass
        self.s=Session();profile=root/'Autotest-unit';target=profile/'saves';target.mkdir(parents=True)
        self.s.state={'id':'unit-01','testProfile':str(profile),'testProfileName':profile.name,
                      'ownedSaveDirectory':str(target),'configuration':{'allow_owned_save_load':True,'profiles':str(root)},
                      'preflight':{'profile':'Original'},'game':{'pid':17,'birth':123},'port':99,
                      'gameplayBootstrap':{'completed':True},'scenario':{},
                      'platformReferences':{'old-tag':{'id':'0xFF001234'}},'probeObjectLive':True}
        self.s.state.update(ownedWorldGeneration=1, initialWorldTransition={
            'completed': True, 'afterGame': dict(self.s.state['game']), 'worldGeneration': 1, 'cursor': 0})
        self.s.save=lambda:None;self.s.capture_probe_cursor=lambda:0
        self.s.phase=lambda *a:None
        self.s.invalidate_probe_reference=lambda reason:self.s.state.update(probeObjectLive=False)
        self.s.log=lambda *a,**k:None
        self.calls=[];self.end=100
        self.scene={'playerLoaded':True,'cell':{'editorId':'QASmoke','formId':'0x00032AE7'}}
        self.menus={'messageBoxOpen':False,'openMenus':[],'menuStates':[]}
        self.s.tool=lambda *a,**k:{}
        self.pause=lambda seconds:None
        self.remaining=lambda:30
        self.pap=lambda *a,**k:str(target)
    def guard_world(self):
        from skyrim_autotest.initial_world import completed_transition
        completed_transition(self.s.state)
        return []
    def call(self, tool, args):
        self.calls.append((tool,args))
        if tool=='game' and args['action']=='save':
            target=Path(self.s.state['ownedSaveDirectory'])
            (target/(args['name']+'.ess')).write_bytes(b'TESV_SAVEGAMEtest')
            (target/(args['name']+'.skse')).write_bytes(b'SKSEtest')
        if tool=='game' and args['action']=='load':return {'queued':True,'name':args['name']}
        if tool=='inspect':return self.scene
        if tool=='menu':return self.menus
        return {'queued':True}


def event(seq, name):
    data = {'event': name}
    if name == 'postLoadGame':
        data['loaded'] = True
    return {'seq': seq, 'topic': 'lifecycle', 'data': data}


class OwnedSaveTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.b=Backend(Path(self.tmp.name))
    def request(self, action='save_game'):
        return {'action':action,'saveTag':'stocked-a','scope':'owned-disposable-profile'}
    def test_newgame_without_save_actions_skips_only_prelaunch_challenge(self):
        self.b.s.state['scenario']={'startMode':'new-game','steps':[{'tool':'platform','args':{'operation':'state.read'}}]}
        with patch.object(owned_saves,'prepare_mapping_probe') as prepare:
            owned_saves.prepare_required_mapping_probe(self.b.s,Path(self.b.s.state['ownedSaveDirectory']))
            prepare.assert_not_called()
        self.assertFalse(self.b.s.state['ownedSaveMappingRequired'])
        # A later unexpected save still cannot waive the native MO2 alias proof.
        (Path(self.b.s.state['testProfile'])/'settings.ini').write_text('[General]\nLocalSaves=true\nLocalSettings=true\n',encoding='utf-8')
        self.b.pap=lambda *a,**k:'__MO_Saves\\'
        with self.assertRaisesRegex(ValueError,'probe unavailable'):
            owned_saves.directory(self.b)

    def test_each_declared_save_action_and_poststep_requires_actual_probe(self):
        self.b.s.state.pop('game')
        for action in ('save_game','load_game','restart_game'):
            for key in ('steps','postSteps'):
                self.b.s.state['scenario']={'startMode':'new-game',key:[{'tool':'platform','args':{'operation':'input.perform','request':self.request(action)}}]}
                with self.assertRaisesRegex(ValueError,'Pinned owned fixture needed'):
                    owned_saves.prepare_required_mapping_probe(self.b.s,Path(self.b.s.state['ownedSaveDirectory']))
                self.assertTrue(self.b.s.state['ownedSaveMappingRequired'])

    def test_pinned_fixture_keeps_existing_mapping_challenge(self):
        self.b.s.state['scenario']={'fixture':{'saveStem':'existing'},'steps':[]}
        with patch.object(owned_saves,'prepare_mapping_probe') as prepare:
            owned_saves.prepare_required_mapping_probe(self.b.s,Path(self.b.s.state['ownedSaveDirectory']))
            prepare.assert_called_once()
        self.assertTrue(self.b.s.state['ownedSaveMappingRequired'])
    def complete(self):
        replies=[{'headSeq':1,'events':[event(1,'saveGame')]}, *[{'headSeq':1,'events':[]}]*2]
        with patch('skyrim_autotest.transport.request',side_effect=replies),patch.object(owned_saves.time,'monotonic',side_effect=[0,0,2]):
            return owned_saves.perform(self.b,self.request())
    def test_completion_requires_native_event_and_owned_pair(self):
        result=self.complete()
        self.assertTrue(result['save']['completed'])
        self.assertEqual(result['save']['cell'], self.b.scene['cell'])
        self.assertEqual(len(result['save']['essSha256']),64)
        self.assertEqual(sum(tool=='game' and args['action']=='save' for tool,args in self.b.calls),1)

    def test_bridge_gap_restarts_the_stability_window_including_the_last_read(self):
        from skyrim_autotest.bridge_environment import IncompleteSnapshot
        target = Path(self.b.s.state['ownedSaveDirectory'])
        self.b.s.state['environmentLease'] = {'ownedSaves': {'mode': 'devbench-files'}}
        pair = {'Autotest_unit_01_stocked_a': {k: {'sha256':'a'*64, 'bytes':10} for k in ('ess', 'skse')}}
        gap = IncompleteSnapshot('incomplete co-save')
        reads = iter([{}, pair, gap, pair, pair, gap, pair, pair])
        pauses = []
        self.b.pause = pauses.append
        def observe(state):
            row = next(reads, pair)
            if row is gap:
                raise gap
            return row
        replies = [{'headSeq':1,'events':[event(1,'saveGame')]}, *[{'headSeq':1,'events':[]}]*10]
        with patch.object(owned_saves, 'directory', return_value=target), \
             patch.object(owned_saves, '_bridge_pairs', side_effect=observe), \
             patch('skyrim_autotest.transport.request', side_effect=replies), \
             patch.object(owned_saves.time, 'monotonic', side_effect=[0,0,2,2,4,6,6,8]):
            outcome = owned_saves.perform(self.b, self.request())
        self.assertTrue(outcome['save']['completed'])
        self.assertEqual(pauses, [.2, .25, .2, .25, .2])
        self.assertEqual(sum(tool=='game' and args['action']=='save' for tool,args in self.b.calls), 1)

    def test_queued_save_without_event_never_claims_completion_or_retries(self):
        self.b.pause=lambda value:(_ for _ in ()).throw(TimeoutError('stop'))
        with patch('skyrim_autotest.transport.request',return_value={'headSeq':0,'events':[]}):
            with self.assertRaises(TimeoutError):owned_saves.perform(self.b,self.request())
        self.assertFalse(self.b.s.state['ownedSaves']['stocked-a']['completed'])
        self.assertEqual(sum(tool=='game' and args['action']=='save' for tool,args in self.b.calls),1)
    def test_duplicate_save_tag_is_refused_before_game_mutation(self):
        self.complete();count=len(self.b.calls)
        with self.assertRaisesRegex(ValueError,'already used'):owned_saves.perform(self.b,self.request())
        self.assertEqual(len(self.b.calls),count)
    def test_save_scope_optin_and_native_path_guard(self):
        self.b.s.state['configuration']['allow_owned_save_load']=False
        with self.assertRaisesRegex(ValueError,'not enabled'):owned_saves.perform(self.b,self.request())
        self.b.s.state['configuration']['allow_owned_save_load']=True
        self.b.pap=lambda *a: self.tmp.name
        with self.assertRaisesRegex(ValueError,'Native save path'):owned_saves.perform(self.b,self.request())
        self.assertEqual(self.b.calls,[])
    def test_changed_completed_pair_is_not_loaded(self):
        self.complete();record=self.b.s.state['ownedSaves']['stocked-a'];before=len(self.b.calls)
        (Path(self.b.s.state['ownedSaveDirectory'])/(record['stem']+'.ess')).write_bytes(b'TESV_SAVEGAMEchanged')
        with self.assertRaisesRegex(ValueError,'changed'):owned_saves.perform(self.b,self.request('load_game'))
        self.assertEqual(len(self.b.calls),before)
    def test_same_process_load_requires_ordered_events_common_readiness_and_old_tag_invalidation(self):
        self.complete()
        native=[event(1,'preLoadGame'),event(2,'postLoadGame')]
        with patch('skyrim_autotest.transport.request',side_effect=[{'headSeq':2,'events':native},{'headSeq':2,'events':[]}]), \
             patch('skyrim_autotest.bootstrap.wait_gameplay_ready',return_value=({'playerLoaded':True,'cell':{'editorId':'QASmoke'}},{})) as common, \
             patch('skyrim_autotest.platform.initialize_controllers'):
            value=owned_saves.perform(self.b,self.request('load_game'))['lifecycle']
        self.assertTrue(value['worldReady']);self.assertTrue(value['generationChanged'])
        self.assertFalse(value['pidChanged']);self.assertTrue(value['oldReferenceTagsInvalidated'])
        self.assertEqual(self.b.s.state['platformReferences'],{})
        self.assertIn('old-tag',self.b.s.state['invalidatedReferenceTags'])
        common.assert_called_once()
        self.assertEqual(common.call_args.kwargs['deadline'],self.b.end)
        self.assertNotIn('owned_modal', common.call_args.kwargs)

    def test_load_uses_the_bound_save_cell_after_an_executor_cell_transfer(self):
        state = self.b.s.state
        state['scenario'] = {'cell':'RealmLorkhan', 'kind':'vr-mobility-probe', 'physicalGrab':True}
        state['ownedWorldGeneration'] = 2
        state['probeFixtureTransition'] = {**state['initialWorldTransition'], 'worldGeneration': 2}
        cell = self.b.scene['cell']
        self.complete()
        native = [event(1,'preLoadGame'), event(2,'postLoadGame')]
        with patch('skyrim_autotest.transport.request', side_effect=[{'headSeq':2,'events':native},{'headSeq':2,'events':[]}]), \
             patch('skyrim_autotest.bootstrap.wait_gameplay_ready') as common, \
             patch('skyrim_autotest.platform.initialize_controllers'):
            lifecycle = owned_saves.perform(self.b, self.request('load_game'))['lifecycle']
        self.assertEqual(common.call_args.args[1], 'QASmoke')
        self.assertTrue(lifecycle['worldReady'])
        self.assertEqual(lifecycle['destinationCell'], cell)
        self.assertEqual(state['ownedLoadTransition']['loadIntent']['destinationCell'], cell)
        self.assertEqual(state['ownedSaves']['stocked-a']['sourceWorldGeneration'], 2)
        self.b.scene = {'playerLoaded':True, 'cell':{'editorId':'QASmoke', 'formId':'0x00000018'}}
        with patch('skyrim_autotest.transport.request', return_value={'headSeq':2,'events':[]}):
            self.assertFalse(owned_saves.observe(self.b, {'observation':'lifecycle.state',
                                                          'afterSaveTag':'stocked-a'})['lifecycle']['worldReady'])

    def test_matching_editor_id_with_another_form_cannot_complete_load(self):
        self.complete()
        self.b.scene['cell']['formId'] = '0x00000018'
        native = [event(1,'preLoadGame'), event(2,'postLoadGame')]
        with patch('skyrim_autotest.transport.request', return_value={'headSeq':2,'events':native}), \
             patch('skyrim_autotest.bootstrap.wait_gameplay_ready'), \
             self.assertRaisesRegex(ValueError, 'saved gameplay cell'):
            owned_saves.perform(self.b, self.request('load_game'))
        self.assertFalse(self.b.s.state['ownedLoadTransition']['completed'])
        self.assertFalse(self.b.s.state['gameplayBootstrap']['completed'])

    def test_save_refuses_an_unnamed_unidentified_or_blocked_cell_before_mutation(self):
        for cell, blocked in (({'editorId':'', 'formId':'0x00032AE7'}, False),
                              ({'editorId':'QASmoke'}, False),
                              ({'editorId':'QASmoke', 'formId':'0x00032AE7'}, True)):
            with self.subTest(cell=cell, blocked=blocked):
                self.b.scene['cell'] = cell
                self.b.menus['messageBoxOpen'] = blocked
                with self.assertRaisesRegex(ValueError, 'ready named cell'):
                    owned_saves.perform(self.b, self.request())
        self.assertFalse(any(tool == 'game' for tool, _ in self.b.calls))

    def test_blocked_save_names_the_rollover_without_loosening_admission(self):
        self.b.menus.update(menuObservationContract='official-menu-blockedBy',
                            openMenus=['HUD Menu', 'WSActivateRollover'])
        with self.assertRaisesRegex(ValueError, 'Menu guard.*WSActivateRollover'):
            owned_saves.perform(self.b, self.request())
        self.assertFalse(any(tool == 'game' for tool, _ in self.b.calls))

    def test_save_does_not_complete_if_a_cell_transition_occurs_while_settling(self):
        replies = [{'headSeq':1,'events':[event(1,'saveGame')]}, {'headSeq':1,'events':[]},
                   {'headSeq':2,'events':[{'seq':2,'topic':'scene.cellLoaded','data':{'cell':'Other'}}]}]
        with patch('skyrim_autotest.transport.request', side_effect=replies), \
             patch.object(owned_saves.time, 'monotonic', side_effect=[0,0,2]), \
             self.assertRaisesRegex(ValueError, 'World changed while saving'):
            owned_saves.perform(self.b, self.request())
        self.assertFalse(self.b.s.state['ownedSaves']['stocked-a']['completed'])

    def test_legacy_save_retains_only_its_explicit_named_cell_contract(self):
        state = self.b.s.state
        self.complete()
        del state['ownedSaves']['stocked-a']['cell']
        with self.assertRaisesRegex(ValueError, 'no declared gameplay cell'):
            owned_saves.perform(self.b, self.request('load_game'))
        state['scenario'] = {'cell':'QASmoke'}
        native = [event(1,'preLoadGame'), event(2,'postLoadGame')]
        with patch('skyrim_autotest.transport.request', side_effect=[{'headSeq':2,'events':native},{'headSeq':2,'events':[]}]), \
             patch('skyrim_autotest.bootstrap.wait_gameplay_ready'), \
             patch('skyrim_autotest.platform.initialize_controllers'):
            lifecycle = owned_saves.perform(self.b, self.request('load_game'))['lifecycle']
        self.assertTrue(lifecycle['worldReady'])
        self.assertEqual(lifecycle['destinationCell'], {'editorId':'QASmoke'})
    def test_unordered_postload_cannot_be_completion(self):
        self.complete()
        with patch('skyrim_autotest.transport.request',return_value={'headSeq':1,'events':[event(1,'postLoadGame')]}):
            with self.assertRaisesRegex(ValueError,'unique ordered'):owned_saves.perform(self.b,self.request('load_game'))
        self.assertFalse(self.b.s.state['gameplayBootstrap']['completed'])

    def test_later_load_event_before_ready_cannot_commit_the_checkpoint(self):
        self.complete()
        native = [event(1, 'preLoadGame'), event(2, 'postLoadGame')]
        later = [event(3, 'preLoadGame')]
        replies = [{'headSeq': 2, 'events': native}, {'headSeq': 3, 'events': later}]

        def wait_for_world(*args, lifecycle_poll, **kwargs):
            lifecycle_poll()

        with (patch('skyrim_autotest.transport.request', side_effect=replies),
              patch('skyrim_autotest.bootstrap.wait_gameplay_ready', side_effect=wait_for_world),
              self.assertRaisesRegex(ValueError, 'Additional world transition')):
            owned_saves.perform(self.b, self.request('load_game'))
        self.assertFalse(self.b.s.state['ownedLoadTransition']['completed'])
        self.assertFalse(self.b.s.state['gameplayBootstrap']['completed'])
        self.assertEqual(sum(tool == 'game' and args['action'] == 'load' for tool, args in self.b.calls), 1)

    def test_failed_skse_result_is_terminal_before_settle_or_redispatch(self):
        self.complete()
        native = [event(1, 'preLoadGame'), event(2, 'postLoadGame')]
        native[-1]['data'].update(loaded=False, success=True)
        with (patch('skyrim_autotest.transport.request', return_value={'headSeq': 2, 'events': native}),
              patch('skyrim_autotest.bootstrap.wait_gameplay_ready') as settle,
              self.assertRaisesRegex(ValueError, 'postLoadGame.loaded')):
            owned_saves.perform(self.b, self.request('load_game'))
        settle.assert_not_called()
        self.assertFalse(self.b.s.state['ownedLoadTransition']['completed'])
        self.assertEqual(sum(tool == 'game' and args['action'] == 'load' for tool, args in self.b.calls), 1)

    def test_native_explicit_failed_load_cannot_commit(self):
        self.complete()
        native = [event(1, 'preLoadGame'), event(2, 'postLoadGame')]
        native[1]['data']['success'] = False
        with (patch('skyrim_autotest.transport.request', return_value={'headSeq': 2, 'events': native}),
              self.assertRaisesRegex(ValueError, 'failed owned load')):
            owned_saves.perform(self.b, self.request('load_game'))
        self.assertFalse(self.b.s.state['ownedLoadTransition']['completed'])

    def test_restart_load_requires_new_process_common_startup_then_ordered_native_load(self):
        self.complete()
        def restart(b):
            b.s.state['game']={'pid':18,'birth':456}
            b.s.state['gameRestartTransition']={'completed':False,'stage':'loading','ordinal':1,
                                                'afterGame':b.s.state['game']}
        native=[event(1,'preLoadGame'),event(2,'postLoadGame')]
        with patch('skyrim_autotest.game_restart.start',side_effect=restart), \
             patch('skyrim_autotest.bootstrap.prepare_startup_screen') as startup, \
             patch('skyrim_autotest.transport.request',side_effect=[{'headSeq':0,'events':[]},
                 {'headSeq':2,'events':native},{'headSeq':2,'events':[]}]), \
             patch('skyrim_autotest.bootstrap.wait_gameplay_ready',return_value=({'playerLoaded':True,'cell':{'editorId':'QASmoke'}},{})) as ready, \
             patch('skyrim_autotest.platform.initialize_controllers'):
            value=owned_saves.perform(self.b,self.request('restart_game'))['lifecycle']
        self.assertTrue(value['pidChanged']);self.assertTrue(value['worldReady'])
        self.assertTrue(self.b.s.state['gameRestartTransition']['completed'])
        startup.assert_called_once();ready.assert_called_once()

    def test_se_restart_load_uses_native_listener_cursor_without_pregame_papyrus(self):
        self._se_restart(False)

    def test_se_restart_uses_source_gmsts_for_double_checked_native_menu(self):
        self._se_restart(True)

    def _se_restart(self, modal):
        from skyrim_autotest import load_modal
        self.complete()
        self.b.s.state['configuration']['game_edition'] = 'se'
        target = Path(self.b.s.state['ownedSaveDirectory'])
        def pap(*args):
            self.assertTrue(self.b.s.state['game']['pid'] == 17 or self.b.s.state['gameplayBootstrap']['completed'])
            return str(target)
        self.b.pap = pap
        execute = self.b.call
        settings = {key:key for key in load_modal.KEYS}
        settings.update(sLoadVanillaSaveWithMods='Creations?', sYes='Yes', sNo='No')
        def prepare(backend):
            self.assertEqual(backend.s.state['game']['pid'], 17)
            return settings
        replies = []
        def call(tool, args):
            result = execute(tool, args)
            if tool == 'menu' and modal and self.b.s.state['game']['pid']==18:
                replies.append(args['action'])
                if args['action'] == 'list' and 'accept' not in replies:
                    return {'messageBoxOpen':True}
                if args['action'] == 'describe':
                    return dict(messageBoxOpen=True, bodyText='Creations?', buttons=['Yes','No'], cancelIndex=-1)
                if args['action'] == 'accept':
                    return dict(queued=True, action='accept', index=0)
            if tool == 'game' and args['action'] == 'list':
                self.assertNotIn('dir', args)
                self.assertTrue((target / (args['filter'] + '.ess')).is_file())
                return {'dir': str(target), 'count': 1, 'returned': 1, 'truncated': False, 'metaAvailable': True,
                        'saves': [{'name': args['filter'], 'meta': {'playerName': 'Fixture'}}]}
            return result
        self.b.call = call
        def restart(b):
            game = {'pid': 18, 'birth': 456}
            b.s.state.update(game=game, seStartupAdmission={'game': game, 'completed': True, 'cursor': 3},
                             gameRestartTransition={'completed': False, 'stage': 'loading', 'ordinal': 1,
                                                    'afterGame': game})
        native_startup = [event(1, 'dataLoaded'),
                          {'seq': 2, 'topic': 'menu', 'data': {'name': 'Main Menu', 'opening': True}},
                          *[{'seq': seq, 'topic': 'input', 'data': {}} for seq in range(3, 6)]]
        offset = int(modal)
        lifecycle = [event(6+offset, 'preLoadGame'), event(7+offset, 'postLoadGame')]
        opening = [{'headSeq':6,'events':[{'seq':6, 'topic':'menu',
                    'data':{'name':'MessageBoxMenu','opening':True}}]}] if modal else []
        with patch('skyrim_autotest.game_restart.start', side_effect=restart), \
             patch('skyrim_autotest.startup_ui.listener_baseline', return_value=({}, 5)) as baseline, \
             patch('skyrim_autotest.load_modal.prepare', side_effect=prepare) as gmst, \
             patch('skyrim_autotest.bootstrap.prepare_startup_screen') as startup, \
             patch('skyrim_autotest.transport.request', side_effect=[{'headSeq': 5, 'events': native_startup},
                 *opening, {'headSeq': 7+offset, 'events': lifecycle}, {'headSeq': 7+offset, 'events': []}]), \
             patch('skyrim_autotest.bootstrap.wait_gameplay_ready', return_value=({'playerLoaded': True}, {})), \
             patch('skyrim_autotest.platform.initialize_controllers'):
            value = owned_saves.perform(self.b, self.request('restart_game'))['lifecycle']
        self.assertTrue(value['pidChanged'] and value['worldReady'])
        self.assertEqual(self.b.s.state['ownedLoadTransition']['cursorBefore'], 5)
        self.assertEqual(baseline.call_args.args[1], 3)
        self.assertEqual(baseline.call_args.kwargs['deadline'], self.b.end)
        self.assertTrue(self.b.s.state['gameRestartTransition']['completed'])
        commands = [args for tool, args in self.b.calls if tool == 'game']
        self.assertEqual([args['action'] for args in commands], ['save', 'list', 'load'])
        self.assertNotIn('dir', commands[-1])
        gmst.assert_called_once_with(self.b)
        if modal:
            self.assertEqual(replies[:4], ['list','describe','describe','accept'])
            self.assertEqual(replies.count('accept'), 1)
        startup.assert_not_called()

    def test_exact_confirmation_rechecks_the_live_bridge_pair_without_opening_profile_files(self):
        from skyrim_autotest.fixture_confirmation import confirm_pending_owned_load
        self.complete()
        state = self.b.s.state
        tag = self.request()['saveTag']
        record = state['ownedSaves'][tag]
        state['environmentLease'] = {'ownedSaves': {'mode':'devbench-files'}}
        policy = dict(bodyText='Load?', buttons=['Yes','No'], index=0)
        state['configuration'].update(game_edition='se', owned_fixture_confirmation=policy)
        intent = dict(requestAttempted=True, acknowledged=True, game=state['game'], saveTag=tag,
                      stem=record['stem'], files=record['files'], directory=state['ownedSaveDirectory'])
        transition = state['ownedLoadTransition'] = dict(loadIntent=intent, completed=False, saveTag=tag)
        dialog = dict(bodyText='Load?', buttons=['Yes','No'], messageBoxOpen=True, cancelIndex=-1)
        with patch.object(owned_saves, 'pair', side_effect=AssertionError('local read')), \
             patch.object(owned_saves, '_bridge_pairs', side_effect=[{}, {record['stem']:record['files']}]), \
             patch.object(self.b, 'call', side_effect=[dialog,dialog,dialog,
                 dict(action='accept', queued=True, index=0), {}]) as calls:
            with self.assertRaisesRegex(ValueError, 'changed'):
                confirm_pending_owned_load(self.b, transition, record)
            self.assertNotIn('exactConfirmation', transition)
            self.assertTrue(confirm_pending_owned_load(self.b, transition, record))
            self.assertTrue(transition['exactConfirmation']['acknowledged'])
            self.assertEqual(sum(c.args[1]['action']=='accept' for c in calls.call_args_list), 1)

    def test_virtual_vr_postload_prompt_requires_an_exact_current_pair_and_observed_closure(self):
        self.complete()
        state = self.b.s.state
        policy = dict(bodyText='First run\nSetup?', buttons=['Setup','Close'], index=1)
        state['configuration'].update(game_edition='vr', owned_fixture_confirmation=policy)
        modal = dict(bodyText=policy['bodyText'], buttons=policy['buttons'], messageBoxOpen=True, cancelIndex=-1)
        native = [event(1,'preLoadGame'),event(2,'postLoadGame')]
        def settle(*args, owned_modal, **kwargs):
            with patch.object(self.b, 'call', side_effect=[
                    modal, modal, dict(action='accept',queued=True,index=1),
                    dict(messageBoxOpen=True,openMenus=['MessageBoxMenu']), self.b.menus]) as calls:
                self.assertTrue(owned_modal())
                self.assertEqual([c.args[1]['action'] for c in calls.call_args_list],
                                 ['describe','describe','accept','list','list'])
                self.assertEqual(calls.call_args_list[2].args[1]['index'], 1)
        with patch('skyrim_autotest.transport.request',side_effect=[
                {'headSeq':2,'events':native},{'headSeq':2,'events':[]}]), \
             patch('skyrim_autotest.bootstrap.wait_gameplay_ready', side_effect=settle), \
             patch('skyrim_autotest.platform.initialize_controllers'):
            value=owned_saves.perform(self.b,self.request('load_game'))['lifecycle']
        self.assertTrue(value['worldReady'])
        self.assertTrue(state['ownedLoadTransition']['exactConfirmation']['closureObserved'])

    def test_virtual_vr_postload_prompt_never_guesses_or_replays_a_lost_answer(self):
        from skyrim_autotest.fixture_confirmation import confirm_pending_owned_load
        self.complete()
        state, tag = self.b.s.state, self.request()['saveTag']
        record = state['ownedSaves'][tag]
        policy = dict(bodyText='Welcome', buttons=['Configure','Close'], index=1)
        cfg = state['configuration']
        cfg.update(game_edition='vr', owned_fixture_confirmation=policy)
        intent = dict(requestAttempted=True, acknowledged=True, game=state['game'], saveTag=tag,
                      stem=record['stem'], files=record['files'], directory=state['ownedSaveDirectory'])
        tr = state['ownedLoadTransition'] = dict(loadIntent=intent, completed=False, saveTag=tag)
        modal = dict(bodyText='Welcome', buttons=policy['buttons'], messageBoxOpen=True, cancelIndex=-1)
        def answer():
            return confirm_pending_owned_load(self.b, tr, record, after_load=True)
        with patch.object(self.b, 'call') as call:
            with self.assertRaises(ValueError):
                confirm_pending_owned_load(self.b, tr, record)
            cfg['vr_hardware'] = {}
            with self.assertRaises(ValueError):
                answer()
            del cfg['vr_hardware']
            intent['acknowledged'] = False
            with self.assertRaises(ValueError):
                answer()
            intent['acknowledged'] = True
            call.assert_not_called()
            call.side_effect = [dict(modal,bodyText='Another'),dict(modal,buttons=policy['buttons'][::-1]),
                                dict(modal,cancelIndex=0),modal,dict(modal,buttons=['Setup','Close'])]
            self.assertFalse(answer())
            self.assertFalse(answer())
            with self.assertRaisesRegex(ValueError,'cancel'):
                answer()
            with self.assertRaisesRegex(ValueError,'changed'):
                answer()
            self.assertNotIn('exactConfirmation', tr)
            call.side_effect = [modal,modal,TimeoutError(),modal]
            with self.assertRaises(TimeoutError):
                answer()
            with self.assertRaisesRegex(ValueError,'never replay'):
                answer()
            self.assertEqual(sum(c.args[1]['action']=='accept' for c in call.call_args_list),1)
            self.assertFalse(tr['exactConfirmation']['acknowledged'])

    def test_se_restart_mapping_refuses_a_matching_marker_in_a_foreign_native_folder(self):
        state = self.b.s.state
        state['configuration']['skse_logs'] = str(Path(self.tmp.name) / 'documents' / 'SKSE')
        marker = 'Autotest_Map_nonce'
        receipt = {'dir': str(Path(self.tmp.name) / 'foreign'), 'count': 1, 'returned': 1, 'truncated': False,
                   'metaAvailable': True, 'saves': [{'name': marker, 'meta': {'playerName': 'Fixture'}}]}
        with patch.object(self.b, 'call', return_value=receipt) as invoke:
            with self.assertRaisesRegex(ValueError, 'differs from the owned profile'):
                owned_saves._verify_restart_save_mapping(self.b, Path(state['ownedSaveDirectory']), marker)
        invoke.assert_called_once_with('game', {'action': 'list', 'filter': marker, 'limit': 2, 'detail': True})
    def test_lifecycle_gap_and_leading_head_are_not_skipped(self):
        with patch('skyrim_autotest.transport.request',return_value={'headSeq':2,'events':[event(2,'saveGame')]}):
            with self.assertRaisesRegex(ValueError,'gap'):owned_saves.Events(self.b,0).read()
        with patch('skyrim_autotest.transport.request',side_effect=[{'headSeq':1,'events':[]},{'headSeq':1,'events':[event(1,'saveGame')]}]):
            self.assertEqual(len(owned_saves.Events(self.b,0).read()),1)
    def test_flat_names_and_valid_pair_headers_required(self):
        directory=Path(self.b.s.state['ownedSaveDirectory'])
        with self.assertRaisesRegex(ValueError,'flat'):owned_saves.pair(directory,'../foreign')
        (directory/'bad.ess').write_bytes(b'not-a-save');(directory/'bad.skse').write_bytes(b'SKSEtest')
        with self.assertRaisesRegex(ValueError,'header'):owned_saves.pair(directory,'bad')

    def test_wrong_load_ack_name_refuses_before_native_completion_or_replay(self):
        self.complete();original=self.b.call
        def call(tool,args):
            result=original(tool,args)
            if tool=='game' and args.get('action')=='load':return {'queued':True,'name':'other'}
            return result
        self.b.call=call
        with self.assertRaisesRegex(ValueError,'acknowledgement unavailable'):
            owned_saves.perform(self.b,self.request('load_game'))
        loads=[r for r in self.b.calls if r[0]=='game' and r[1]['action']=='load']
        self.assertEqual(len(loads),1)
        self.assertFalse(self.b.s.state['ownedLoadTransition']['loadIntent']['acknowledged'])

    def virtual_mapping(self, exposed=True):
        target=Path(self.b.s.state['ownedSaveDirectory'])
        contents=b'TESV_SAVEGAMEpinnedfixture'
        (target/'fixture.ess').write_bytes(contents)
        self.b.s.state['fixture']={'saveStem':'fixture','essSha256':hashlib.sha256(contents).hexdigest()}
        self.b.s.state['configuration']['skse_logs']=str(Path(self.tmp.name)/'MyGames/SKSE')
        (target.parent/'settings.ini').write_text('[General]\nLocalSaves=true\nLocalSettings=true\n')
        game=self.b.s.state.pop('game')
        owned_saves.prepare_mapping_probe(self.b.s,target)
        self.b.s.state['game']=game
        self.b.pap=lambda *a,**k:'__MO_Saves\\'
        def listing(tool,args):
            self.assertEqual(tool,'game');self.assertEqual(args['action'],'list')
            self.b.calls.append((tool,args))
            saves=[{'name':p.stem,'meta':{}} for p in target.glob(args['filter']+'*.ess')] if exposed else []
            return {'dir':str(Path(self.tmp.name)/'MyGames/__MO_Saves'),'truncated':False,
                    'count':len(saves),'returned':len(saves),'metaAvailable':bool(saves),'saves':saves}
        self.b.call=listing
        return target

    def test_mo2_alias_requires_live_read_of_unique_prelaunch_pinned_probe(self):
        target=self.virtual_mapping()
        self.assertEqual(owned_saves.directory(self.b),target)
        self.assertEqual(len(self.b.calls),1)
        self.assertEqual(len(list(target.glob('Autotest_Map_*'))),1)
        # No save/load request was used to establish the directory mapping.
        self.assertTrue(all(args['action']=='list' for tool,args in self.b.calls))

    def test_mo2_alias_without_actual_mapping_or_local_flags_stops_before_save(self):
        target=self.virtual_mapping(exposed=False)
        with self.assertRaisesRegex(ValueError,'cannot read exact'):owned_saves.directory(self.b)
        self.assertEqual(len(list(target.glob('Autotest_Map_*'))),1)
        (target.parent/'settings.ini').write_text('[General]\nLocalSaves=false\nLocalSettings=true\n')
        self.b.calls=[]
        with self.assertRaisesRegex(ValueError,'local saves/settings'):owned_saves.directory(self.b)
        self.assertEqual(self.b.calls,[])

    def test_mo2_mapping_never_accepts_generic_relative_save_directory(self):
        self.virtual_mapping();self.b.pap=lambda *a,**k:'Saves\\'
        with self.assertRaisesRegex(ValueError,'Native save path'):owned_saves.directory(self.b)
        self.assertEqual(self.b.calls,[])

    def test_mapping_probe_cannot_be_created_after_launch_or_changed_before_guard(self):
        target=self.virtual_mapping()
        with self.assertRaisesRegex(ValueError,'precede game launch'):owned_saves.prepare_mapping_probe(self.b.s,target)
        Path(self.b.s.state['ownedSaveMappingProbe']['path']).write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError,'probe changed'):owned_saves.directory(self.b)
        self.assertEqual(self.b.calls,[])

    def test_load_rejects_missing_unknown_foreign_or_ambiguous_before_intent(self):
        self.complete()
        state = self.b.s.state
        state['devbenchFeatures'] = dict(game=state['game'].copy(), port=state['port'], savePlugins=True)
        name = state['ownedSaves']['stocked-a']['stem']
        clean = dict(status='clean', missingCount=0, missingPlugins=[])
        good = dict(dir=state['ownedSaveDirectory'], count=1, returned=1, truncated=False,
                    saves=[dict(name=name, pluginCheck=clean)])
        for change in (dict(truncated=True), dict(returned=True), dict(count=2), dict(dir=self.tmp.name),
                       dict(saves=[dict(name=name + '_other', pluginCheck=clean)]),
                       *(dict(saves=[dict(name=name, pluginCheck=v)]) for v in
                         (None, dict(status='missing', missingCount=1, missingPlugins=['Other.esp']),
                          dict(status='unknown'), dict(clean, missingCount=False), dict(clean, missingPlugins=['X'])))):
            with self.subTest(change=change), patch.object(self.b, 'call', return_value={**good, **change}) as native:
                with self.assertRaises(ValueError):
                    owned_saves.perform(self.b, self.request('load_game'))
                native.assert_called_once_with('game', dict(action='list', filter=name, limit=2, checkPlugins=True))
                self.assertNotIn('ownedLoadTransition', state)
                self.assertTrue(state['gameplayBootstrap']['completed'])

    def test_strict_load_rejects_an_incomplete_reply_and_never_retries_loose(self):
        self.complete()
        state = self.b.s.state
        state['devbenchFeatures'] = dict(game=state['game'].copy(), port=state['port'], savePlugins=True)
        name = state['ownedSaves']['stocked-a']['stem']
        original = self.b.call
        clean = dict(status='clean', missingCount=0, missingPlugins=[])
        def game(tool, args):
            if tool == 'game' and args['action'] == 'list':
                return dict(dir=state['ownedSaveDirectory'], count=1, returned=1, truncated=False,
                            saves=[dict(name=name, pluginCheck=clean)])
            if tool == 'game' and args['action'] == 'load':
                self.b.calls.append((tool, args))
                return dict(queued=True, action='load', name=name, pluginCheck={'status': 'unknown'})
            return original(tool, args)
        self.b.call = game
        with self.assertRaisesRegex(ValueError, 'clean plugin list'):
            owned_saves.perform(self.b, self.request('load_game'))
        self.assertFalse(state['ownedLoadTransition']['loadIntent']['acknowledged'])
        self.assertEqual([a for t, a in self.b.calls if t == 'game' and a['action'] == 'load'],
                         [dict(action='load', name=name, requirePlugins=True)])

    def vr_nonce_mapping(self, edition='vr', files=False):
        from skyrim_autotest import vr_save_mapping as contract

        state = self.b.s.state
        target = Path(state['ownedSaveDirectory'])
        local = Path(self.tmp.name) / 'Documents' / 'Skyrim VR'
        state['configuration'].update(game_edition=edition, skse_logs=str(local/'SKSE'))
        if edition == 'se':
            state['preflight']['dlls'] = {'SKSE/Plugins/DevBench.dll': 'a' * 64}
        else:
            pin = {'mode': 'devbench-files'} if files else {'providerSha256': 'b' * 64}
            state['configuration']['vr_save_mapping'] = {'devbenchSha256': 'a' * 64, **pin}
        state['scenario'] = {'startMode':'new-game', 'cell':'RealmLorkhan',
                             'postSteps':[{'tool':'platform','args':{'request':self.request()}}]}
        (target.parent/'settings.ini').write_text('[General]\nLocalSaves=true\nLocalSettings=true\n')
        game = state.pop('game')
        owned_saves.prepare_required_mapping_probe(self.b.s, target)
        state['game'] = game
        if files:
            state['devbenchFeatures'] = dict(game=game.copy(), port=state['port'], saveFiles=True)
        self.b.pap = lambda *args: '__MO_Saves\\'
        false_fields = {}
        call = self.b.call

        def respond(tool, args):
            if files and tool == 'game':
                self.assertNotIn('dir', args)
                self.b.calls.append((tool, args))
                return dict(dir=str(local / contract.ALIAS), count=0, returned=0, truncated=False, saves=[])
            if files and tool == 'files':
                self.b.calls.append((tool, args))
                probe = state['ownedSaveMappingProbe']
                path = '__MO_Saves/Autotest_Map_' + probe['marker'] + '.probe'
                self.assertEqual(args, dict(action='read', root='mygames', path=path, encoding='text'))
                return {**dict(root='mygames', path=path, bytes=32, content=probe['nonce'], encoding='text'),
                        **false_fields}
            if tool != 'inspect' or args.get('kind') not in ('extensions', contract.PROVIDER):
                return call(tool, args)
            self.b.calls.append((tool, args))
            if args['kind'] == 'extensions':
                return {'extensions': [{'kind': contract.PROVIDER, 'descriptor': {
                    'version': '1.0.0', 'readOnly': True, 'inputSchema': contract.INPUT_SCHEMA}}]}
            game = state['game']
            reply = {'protocol':contract.PROTOCOL, 'action':args['action'], 'edition':'vr', 'alias':contract.ALIAS,
                     'readOnly':True, 'ok':True, 'exactBytes':32, 'pid':game['pid'],
                     'createdFileTime100ns':game['birth']}
            if args['action'] == 'mapping_probe':
                reply.update(marker=args['marker'], nonce=args['nonce'], nativeDirectory=str(local / contract.ALIAS))
                reply.update(false_fields)
            return reply

        self.b.call = respond
        self.enterContext(patch.object(contract.inspect_extension, '_module',
                                       side_effect=lambda b, game, pin: dict(pin)))
        return target, false_fields

    def test_se_files_fences_the_loaded_dll_and_alias_without_npc_provider(self):
        target, _ = self.vr_nonce_mapping('se', files=True)
        self.assertEqual(owned_saves.directory(self.b), target)
        self.assertEqual([t for t, _ in self.b.calls], ['game', 'files'])
        self.b.s.state['preflight']['dlls'].clear()
        with self.assertRaisesRegex(ValueError, 'DevBench.dll'):
            owned_saves.directory(self.b)

    def test_native_physical_alias_check_is_bound_before_the_game_reads(self):
        from skyrim_autotest import bridge_readiness, save_mapping
        from skyrim_autotest.session_guard import Blocked
        target, _ = self.vr_nonce_mapping('se', files=True)
        token = target.parent / 'test-token'
        token.write_text('dummy')
        state = self.b.s.state
        state.update(id='unit')
        state['configuration'].update(bridge_port=9050, bridge_token=str(token),
                                      bridge_environment='mo2-environment/1')
        probe = state['ownedSaveMappingProbe']
        probe['kind'] = save_mapping.BRIDGE_NONCE_MODE
        manager = dict(pid=10, birth=3)
        ticket = dict(profile=state['testProfileName'], instanceId='i', serverBootId='b', leaseId='lease')
        state['environmentLease'] = dict(ticket, ownedSaves={'mode':'devbench-files'}, state='prepared',
            saveDirectory=str(target), mapping=probe, launchOperationId='launch', manager=manager,
            guards=dict(originalSaves=True))
        row = dict(ticket, schema='mo2-environment/1', marker=probe['marker'], physicalProbeAbsent=True)
        alias = Path(state['configuration']['skse_logs']).parent / save_mapping.ALIAS
        alias.mkdir(parents=True)
        (alias / ('Autotest_Map_' + probe['marker'] + '.probe')).touch()
        with patch.object(bridge_readiness.native, 'identity', return_value=manager), \
                patch.object(bridge_readiness.transport, 'request', return_value=row) as request:
            for field in ('physicalProbeAbsent','profile','instanceId','serverBootId','leaseId','marker'):
                with self.subTest(field=field), patch.dict(row, {field:False}), self.assertRaises(Blocked):
                    owned_saves.directory(self.b)
            self.assertEqual(self.b.calls, [])
            self.assertEqual(owned_saves.directory(self.b), target)
            self.assertIn('checkProbe=1', request.call_args.args[1])
            self.assertNotIn(probe['nonce'], request.call_args.args[1])
            self.assertEqual([t for t,_ in self.b.calls], ['game', 'files'])

    def test_vr_files_rejects_shadow_replies_and_endpoint_change_without_provider_fallback(self):
        from skyrim_autotest.session_guard import Blocked
        target, fields = self.vr_nonce_mapping(files=True)
        state = self.b.s.state
        self.assertEqual(owned_saves.directory(self.b), target)
        for key, bad in (('bytes', 32.0), ('bytes', 33), ('root', 'data'), ('path', 'foreign'),
                         ('content', '0' * 33), ('content', '0' * 32), ('encoding', 'base64'),
                         ('incomplete', True), ('truncated', True), ('ok', False)):
            fields.clear()
            fields[key] = bad
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, 'exact owned nonce'):
                owned_saves.directory(self.b)
        fields.clear()
        shadow = Path(state['configuration']['skse_logs']).parent / '__MO_Saves' / Path(state['ownedSaveMappingProbe']['path']).name
        shadow.parent.mkdir(parents=True)
        shadow.write_text(state['ownedSaveMappingProbe']['nonce'])
        with self.assertRaisesRegex(ValueError, 'outside'):
            owned_saves.directory(self.b)
        state['game']['birth'] += 1
        with self.assertRaises(Blocked):
            owned_saves.directory(self.b)
        state.pop('devbenchFeatures')
        with self.assertRaisesRegex(ValueError, 'files.read'):
            owned_saves.directory(self.b)
        self.assertTrue(all(t in ('game', 'files') for t, _ in self.b.calls))

    def test_vr_fresh_new_game_stages_only_nonce_and_readmits_a_new_process(self):
        target, _ = self.vr_nonce_mapping()
        state = self.b.s.state
        probe = state['ownedSaveMappingProbe']
        self.assertEqual(probe['kind'], 'vr-native-nonce/1')
        self.assertEqual(list(target.iterdir()), [Path(probe['path'])])
        self.assertEqual(Path(probe['path']).read_bytes(), probe['nonce'].encode('ascii'))
        self.assertEqual(owned_saves.directory(self.b), target)
        self.assertEqual(owned_saves.directory(self.b), target)
        self.assertEqual([args.get('action') for _, args in self.b.calls],
                         [None, 'capabilities', 'mapping_probe', 'mapping_probe'])
        state['game'] = {'pid': 17, 'birth': 999}
        self.assertEqual(owned_saves.directory(self.b), target)
        self.assertEqual(state['vrSaveMappingAdmission']['game'], state['game'])
        self.assertEqual([args.get('action') for _, args in self.b.calls[-3:]],
                         [None, 'capabilities', 'mapping_probe'])

    def test_vr_save_refuses_wrong_native_alias_nonce_and_process(self):
        target, false_fields = self.vr_nonce_mapping()
        for key, value in (('nativeDirectory', str(Path(self.tmp.name)/'Saves')),
                           ('nonce', '0'*32), ('createdFileTime100ns', 124), ('exactBytes', True)):
            with self.subTest(key=key):
                false_fields.clear()
                false_fields[key] = value
                with self.assertRaisesRegex(ValueError, 'Native VR save alias|wrong contract'):
                    owned_saves.perform(self.b, self.request())
        self.b.pap = lambda *args: str(target)
        with self.assertRaisesRegex(ValueError, 'requires the native MO2 local-save alias'):
            owned_saves.perform(self.b, self.request())
        self.assertFalse(any(tool == 'game' for tool, _ in self.b.calls))

    def test_vr_verified_load_uses_engine_default_path_and_owned_tag(self):
        self.vr_nonce_mapping()
        self.complete()
        native = [event(1, 'preLoadGame'), event(2, 'postLoadGame')]
        replies = [{'headSeq': 2, 'events': native}, {'headSeq': 2, 'events': []}]
        with (patch('skyrim_autotest.transport.request', side_effect=replies),
              patch('skyrim_autotest.bootstrap.wait_gameplay_ready')):
            result = owned_saves.perform(self.b, self.request('load_game'))
        self.assertTrue(result['lifecycle']['worldReady'])
        load, = [args for tool, args in self.b.calls if tool == 'game' and args['action'] == 'load']
        self.assertEqual(load, {'action': 'load', 'name': 'Autotest_unit_01_stocked_a'})
    def test_schema_maps_exact_save_and_lifecycle_requests(self):
        platform.validate({'operation':'input.perform','request':self.request()})
        self.assertIn('input.perform',operations())
        self.assertIn('save.essSha256',operations()['world.read']['fields'])
        for tag in ('../foreign','',True):
            req=self.request();req['saveTag']=tag
            with self.assertRaises(ValueError):platform.validate({'operation':'input.perform','request':req})

    @unittest.skipUnless(os.name=='nt','Windows writer sharing contract')
    def test_exclusive_pair_read_refuses_open_writer(self):
        target=Path(self.b.s.state['ownedSaveDirectory'])
        (target/'locked.ess').write_bytes(b'TESV_SAVEGAMEtest')
        (target/'locked.skse').write_bytes(b'SKSEtest')
        with (target/'locked.ess').open('ab'):
            self.assertIsNone(owned_saves.pair(target,'locked'))
        self.assertIsNotNone(owned_saves.pair(target,'locked'))
