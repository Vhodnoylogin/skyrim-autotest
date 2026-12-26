"""Continuation observes the live fixture; old FormIDs never drive later cleanup."""
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import Mock, patch
from skyrim_autotest import fixture_actors, scenarios, runner, vr_probe

class OwnedActorReferenceTests(unittest.TestCase):
    def test_numeric_reference_can_be_reused_by_one_new_actor_without_rebinding_old_tag(self):
        game = {'pid': 41}
        spec = {'reference': '0xFF001234', 'base': '0x000A2C91'}

        def creation(generation):
            identifier = str(generation) * 32
            return {**spec, 'status': 'created', 'game': game, 'worldGeneration': generation,
                    'runId': 'run', 'creationId': identifier, 'incarnation': {'runtimeHandle': generation},
                    'creationWitness': {**spec, 'method': 'ObjectReference.PlaceAtMe', 'runId': 'run',
                                        'creationId': identifier, 'anchor': '0x00000014', 'count': 1,
                                        'nativeReturned': True, 'priorActorCount': 0, 'priorActorsSha256': 'a' * 64}}

        old, current = creation(1), creation(2)
        records = {'before-load': old}
        session = Mock(state={'id': 'run', 'game': game, 'ownedWorldGeneration': 2,
                              'interactiveActorFixtures': records})
        with self.assertRaisesRegex(fixture_actors.BindingError, 'stale'):
            fixture_actors.require_fixture(session, spec)
        records['after-load'] = current
        self.assertIs(fixture_actors.require_fixture(session, spec), current)
        self.assertIs(fixture_actors.require_fixture_tag(session, 'after-load'), current)
        with self.assertRaisesRegex(fixture_actors.BindingError, 'tag'):
            fixture_actors.require_fixture_tag(session, 'before-load')
        records['ambiguous-current-tag'] = dict(current)
        with self.assertRaisesRegex(fixture_actors.BindingError, 'one exact'):
            fixture_actors.require_fixture(session, spec)


class FixtureLifetimeTests(unittest.TestCase):
    class Session:
        def __init__(self,directory):
            self.dir=Path(directory)
            self.state={'probeObject':'0xFF001234','probeObjectLive':True,'checks':[]}
            self.tools=[]
        def save(self):pass
        def log(self,*args,**kwargs):pass
        def phase(self,*args):pass
        def validate_probe_reference(self,timeout=3):
            if self.state.get("probeObjectLive") is not True:raise runner.Blocked("Invalid reference")
        def tool(self,name,args,timeout=12,deadline=None):
            self.tools.append(args)
            return {'live':self.state.get('probeObjectLive') is True}
    def test_post_step_observes_retained_live_exact_fixture(self):
        with tempfile.TemporaryDirectory() as directory:
            session=self.Session(directory)
            calls=[]
            def probe(session,scenario):
                vr_probe.finish_probe_reference(session,scenario,lambda *a,**k:calls.append((a,k)),'0xFF001234')
            scenario={'kind':'vr-hand-probe','postSteps':[{'name':'live-body','tool':'inspect','args':{'ref':{'$state':'probeObject'}},'assert':[{'path':'live','equals':True}]}]}
            with patch.object(vr_probe,'execute',side_effect=probe):
                scenarios.execute(session,scenario)
            self.assertEqual(calls,[])
            self.assertEqual(session.tools,[{'ref':'0xFF001234'}])
            self.assertEqual(session.state['checks'][0]['result'],'passed')
            self.assertFalse(session.state['postStepsActive'])
    def test_no_post_step_keeps_original_immediate_cleanup(self):
        with tempfile.TemporaryDirectory() as directory:
            session=self.Session(directory)
            calls=[]
            vr_probe.finish_probe_reference(session,{},lambda *a,**k:calls.append((a,k)),'0xFF001234')
            self.assertEqual([call[0][1] for call in calls],['Disable','Delete'])
            self.assertFalse(session.state['probeObjectLive'])
    def test_world_change_invalidates_typed_reference_before_reused_form_can_be_requested(self):
        with tempfile.TemporaryDirectory() as directory:
            session=runner.Session(directory,{'probeObject':'0xFF001234','probeObjectLive':True,'postStepsActive':True,'port':1,'game':{'pid':42}})
            with patch.object(runner.transport,'request',side_effect=[{'pid':42},{'queued':True}]),patch.object(runner.native,'alive',return_value=True):
                session.tool('game',{'action':'load','name':'another'})
            with self.assertRaisesRegex(ValueError,'invalidated'):
                scenarios.resolve_args({'self':{'form':{'$state':'probeObject'}}},session.state)
            calls=[]
            vr_probe.finish_probe_reference(session,{'postSteps':[{}]},lambda *a,**k:calls.append((a,k)),'0xFF001234')
            self.assertEqual(calls,[]) # no late Disable/Delete of a possibly reused ID
            self.assertFalse(session.state['probeObjectLive'])
    def test_default_cleanup_cannot_delete_an_invalidated_form_id(self):
        with tempfile.TemporaryDirectory() as directory:
            session=self.Session(directory)
            session.state['probeObjectLive']=False
            calls=[]
            with self.assertRaisesRegex(runner.Blocked,'Invalid reference'):
                vr_probe.finish_probe_reference(session,{},lambda *a,**k:calls.append((a,k)),'0xFF001234')
            self.assertEqual(calls,[])

    def test_impulse_is_not_a_world_change_but_arbitrary_console_is(self):
        self.assertFalse(runner.changes_reference_world('papyrus',{'action':'call','script':'ObjectReference','function':'ApplyHavokImpulse'}))
        self.assertTrue(runner.changes_reference_world('console',{'action':'exec','command':'bat unknown-script'}))
        self.assertTrue(runner.changes_reference_world('papyrus',{'action':'call','script':'Game','function':'LoadGame'}))

class PersistentFixtureAdmissionTests(unittest.TestCase):
    def test_live_missing_or_malformed_identity_api_refuses_before_fixture_intent(self):
        base = '0x000A2C91'
        policy = {'schemaVersion': 1, 'fixtureActorBases': [base], 'allowedRaceForms': [],
                  'bindings': [{'id': 'read-race', 'script': 'Actor', 'function': 'GetRace',
                                'scope': 'member', 'params': [], 'returnType': 'race', 'effect': 'read',
                                'actorSelf': True, 'actorArgs': [], 'raceArgs': [], 'completion': 'native-return'}]}
        types = {'action': 'string', 'reference': 'string', 'base': 'string', 'timeoutMs': 'integer'}
        valid = {'name': 'npc_persistence', 'inputSchema': {'type': 'object',
                 'properties': {key: {'type': kind} for key, kind in types.items()}}}
        invalid = {'name': 'npc_persistence', 'inputSchema': {'type': 'object',
                   'properties': {**valid['inputSchema']['properties'], 'reference': {'type': 'integer'}}}}
        cases = [(True, [], 41, 'tool-not-registered'), (True, [invalid], 41, 'incompatible-schema'),
                 (True, [valid, valid], 41, 'ambiguous-registration'), (True, [valid], 42, 'owned endpoint'),
                 (True, [valid], 41, None), (False, [], 41, None)]
        for persistent, tools, pid, refusal in cases:
            with self.subTest(persistent=persistent, tools=tools):
                session = Mock()
                session.state = {'id': 'current-run', 'port': 8920, 'game': {'pid': 41}, 'configuration': {
                    'native_session': {'nativeBindings': policy, 'npcPersistence': True}}}
                session.tool.side_effect = [
                    {'playerLoaded': True, 'cell': {'editorId': 'QASmoke'}},
                    {'messageBoxOpen': False, 'openMenus': [], 'menuStates': []}]
                request = {'tag': 'wolf', 'base': base, 'forwardGameUnits': 100, 'rightGameUnits': 0,
                           'persistentForOwnedSave': persistent}
                with (patch.object(fixture_actors, '_owned'),
                      patch.object(fixture_actors.native, 'alive', return_value=True),
                      patch.object(fixture_actors, '_qualify', side_effect=RuntimeError('fixture metadata reached')),
                      patch.object(fixture_actors, '_native_call') as mutation,
                      patch.object(runner.transport, 'request', side_effect=[{'tools': tools}, {'pid': pid}]) as registry):
                    error = fixture_actors.BindingError if refusal else RuntimeError
                    message = refusal or 'fixture metadata reached'
                    with self.assertRaisesRegex(error, message):
                        fixture_actors.create(session, request, time.monotonic() + 10, policy)
                if persistent:
                    self.assertEqual([call.args for call in registry.call_args_list],
                                     [(8920, 'api/tools'), (8920, 'api/health')])
                else:
                    registry.assert_not_called()
                mutation.assert_not_called()
                session.save.assert_not_called()
                self.assertFalse(session.state.get('interactiveActorFixtures'))

    def test_declared_persistence_blocks_at_common_gate_before_first_fixture(self):
        from skyrim_autotest.api_contract import NPC_IDENTITY_FIELDS, qualify_declared_capabilities
        session = Mock()
        session.state = {'port': 8920, 'game': {'pid': 41}, 'configuration': {'interactive_session': {}}}
        fields = {key: {'type': kind} for key, kind in NPC_IDENTITY_FIELDS.items()}
        fields['action']['enum'] = ['read', 'bind']
        old_schema = {'name': 'npc_persistence', 'inputSchema': {'type': 'object', 'properties': fields}}
        with (patch.object(fixture_actors.native, 'alive', return_value=True),
              patch.object(runner.transport, 'request', side_effect=[{'tools': [old_schema]}, {'pid': 41}]) as registry):
            qualify_declared_capabilities(session)
            registry.assert_not_called()
            session.phase.assert_not_called()
            session.state['configuration']['interactive_session']['npcPersistence'] = True
            with self.assertRaisesRegex(runner.Blocked, 'incompatible-schema.*action'):
                qualify_declared_capabilities(session)
        session.phase.assert_called_once_with('qualify-declared-capabilities', 8)
        session.log.assert_called_once_with('devbench-capability', tool='npc_persistence', action='identity',
                                            stage='before-scenario', outcome='incompatible-schema',
                                            mismatchedFields=['action'])
        session.tool.assert_not_called()


if __name__=='__main__':unittest.main()
