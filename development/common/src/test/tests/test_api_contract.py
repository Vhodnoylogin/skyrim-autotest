import unittest
from skyrim_autotest import api_contract


class ApiContractTests(unittest.TestCase):
    def test_optional_features_are_bound_to_the_live_registry_and_process(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        def tool(name, /, **fields):
            return dict(name=name, inputSchema=dict(type='object', properties={
                key: dict(type=kind) if isinstance(kind, str) else dict(type='string', enum=kind)
                for key, kind in fields.items()}))

        registry = {'tools': [
            tool('gfx', op=['get', 'batch'], menu='string', path='string', ops='array'),
            tool('files', action=['read'], root=['mygames'], encoding=['text'], path='string'),
            tool('game', action=['list', 'load'], name='string', filter='string', limit='integer',
                 checkPlugins='boolean', requirePlugins='boolean')]}
        s = SimpleNamespace(state={'port': 99, 'game': {'pid': 2, 'birth': 7}})
        with patch('skyrim_autotest.runner.request', return_value=registry):
            api_contract.discover(s)
            for feature in ('gfxBatch', 'savePlugins', 'saveFiles'):
                self.assertTrue(api_contract.supports(s.state, feature))
            s.state['game']['birth'] += 1
            with self.assertRaises(api_contract.Blocked):
                api_contract.supports(s.state, 'saveFiles')
            api_contract.discover(s)
            registry['tools'].append(dict(registry['tools'][0], name='GFX'))
            self.assertFalse(api_contract.gfx_batch(registry))
            with self.assertRaises(api_contract.Blocked):
                api_contract.discover(s)
            s.state.pop('devbenchFeatures')
            registry['tools'][2]['inputSchema']['properties']['requirePlugins']['const'] = False
            api_contract.discover(s)
            self.assertFalse(api_contract.supports(s.state, 'savePlugins'))
            self.assertTrue(api_contract.supports(s.state, 'saveFiles'))
            from skyrim_autotest.owned_saves import load_request
            with self.assertRaisesRegex(ValueError, 'unchecked load'):
                load_request(s.state, 'probe', fixture=True)
            fields = registry['tools'][2]['inputSchema']['properties']
            fields.pop('requirePlugins')
            api_contract.discover(s)
            with self.assertRaisesRegex(ValueError, 'unchecked load'):
                load_request(s.state, 'probe', fixture=True)
            fields.pop('checkPlugins')
            api_contract.discover(s)
            self.assertEqual(load_request(s.state, 'probe', fixture=True), {'action': 'load', 'name': 'probe'})
            s.state['port'] = 3
            with self.assertRaises(api_contract.Blocked):
                api_contract.supports(s.state, 'gfxBatch')

    def test_devbench_release_gate_uses_owned_inspect_state_and_precedes_menu_checks(self):
        from unittest.mock import Mock, patch
        from skyrim_autotest.runner import Blocked, Session

        for edition, exe in (('se', 'SkyrimSE.exe'), ('vr', 'SkyrimVR.exe')):
            base = {'plugin': 'devbench', 'pid': 123, 'port': 8765, 'exe': exe, 'vr': edition == 'vr'}
            for change, error in (
                ({'version': '1.39.0'}, None),
                ({'version': '1.40.1+local'}, None),
                ({'version': '1.38.99'}, '1.39.0 or later'),
                ({'version': '1.39.0-rc1'}, '1.39.0 or later'),
                ({'version': None}, '1.39.0 or later'),
                ({'version': '1.39.0', 'port': 8766}, 'owned game endpoint'),
                ({'version': '1.39.0', 'vr': not base['vr']}, 'owned game endpoint'),
            ):
                with self.subTest(edition=edition, change=change), patch.object(api_contract, 'qualify_readiness') as ready:
                    session = Mock()
                    session.state = {'game': {'pid': 123}, 'port': 8765, 'configuration': {'game_edition': edition}}
                    session.tool.return_value = {**base, **change}
                    if error:
                        with self.assertRaisesRegex(Blocked, error):
                            Session.wait_task_queue(session)
                        ready.assert_not_called()
                        self.assertNotIn('devbenchVersion', session.state)
                    else:
                        Session.wait_task_queue(session)
                        self.assertEqual(session.state['devbenchVersion'], change['version'])
                        ready.assert_called_once_with(session)
                    session.tool.assert_called_once_with('inspect', {'kind': 'state'}, timeout=8)

    def test_stock_menu_descriptor_is_rejected_before_world_or_metadata_mutations(self):
        from unittest.mock import patch, Mock
        from skyrim_autotest.runner import Blocked
        session = Mock(); session.state = {'port': 1}
        with patch('skyrim_autotest.runner.request', return_value={'tools': [{'name':'menu','inputSchema':{'properties':{}}}]}):
            with self.assertRaisesRegex(Blocked, 'blocking-menu annotation interface unavailable'):
                api_contract.qualify_readiness(session)
        session.tool.assert_not_called()

    def test_runtime_readiness_contract_is_not_world_readiness_and_missing_flags_do_not_pass(self):
        from unittest.mock import patch, Mock
        from skyrim_autotest.runner import Blocked
        descriptor={'tools':[{'name':'menu','inputSchema':{'properties':{'includeFlags':{'type':'boolean'}}}}]}
        session=Mock();session.state={'port':1}
        session.tool.return_value={'openMenus':[],'menuStates':[],'messageBoxOpen':False}
        with patch('skyrim_autotest.runner.request',return_value=descriptor):
            api_contract.qualify_readiness(session)
        self.assertNotIn('gameplayBootstrap',session.state)
        self.assertEqual(session.state['readinessApi'],{'nativeMenuFlags':True})
        session.tool.return_value={'openMenus':['HUD Menu'],'menuStates':[],'messageBoxOpen':False}
        with patch('skyrim_autotest.runner.request',return_value=descriptor):
            with self.assertRaisesRegex(Blocked,'incomplete'):api_contract.qualify_readiness(session)
    def test_extension_schema_qualifies_refs_independently_of_host_core_inspect(self):
        descriptor={'readOnly':True,'inputSchema':{'properties':{
            'kind':{'const':'world_observer'},'refs':{'type':'array','maxItems':16}}}}
        self.assertEqual(api_contract.validate_observer_descriptor({'extensions':[
            {'kind':'world_observer','descriptor':descriptor}]}),descriptor)
    def test_missing_duplicate_or_undeclared_observer_query_stops_before_request(self):
        for entries in ([],[{'kind':'world_observer','descriptor':{}}],
                        [{'kind':'world_observer'},{'kind':'world_observer'}]):
            with self.subTest(entries=entries),self.assertRaises(AssertionError):
                api_contract.validate_observer_descriptor({'extensions':entries})
    def test_supported_native_signature_is_read_from_live_metadata(self):
        metadata={'name':'ObjectReference','memberFunctions':[
            {'name':'SetPosition','params':[{'type':'Float','name':v} for v in ('afX','afY','afZ')],
             'returnType':'None','native':True}]}
        checked=api_contract.validate_description('ObjectReference',metadata,'memberFunctions',
                                                    {'SetPosition':['float']*3})
        self.assertEqual(len(checked),1)
        self.assertEqual(checked[0]['params'][2]['name'],'afZ')

    def test_old_nonexistent_per_axis_setter_fails_before_any_call(self):
        metadata={'name':'ObjectReference','memberFunctions':[
            {'name':'SetPosition','params':[{'type':'Float'}]*3}]}
        with self.assertRaisesRegex(AssertionError,'missing ObjectReference.SetPositionX'):
            api_contract.validate_description('ObjectReference',metadata,'memberFunctions',{'SetPositionX':['float']})

    def test_wrong_scope_identity_and_parameter_types_are_rejected(self):
        for value in [
            {'name':'Actor','memberFunctions':[]},
            {'name':'ObjectReference','globalFunctions':[]},
            {'name':'ObjectReference','memberFunctions':[{'name':'SetPosition','params':[{'type':'Bool'}]*3}]},
        ]:
            with self.subTest(value=value),self.assertRaises(AssertionError):
                api_contract.validate_description('ObjectReference',value,'memberFunctions',{'SetPosition':['float']*3})

    def test_only_server_failure_of_metadata_read_can_be_repeated(self):
        from unittest.mock import patch
        from skyrim_autotest.runner import HTTPResponseError
        class Session:
            def __init__(self, status):self.calls=[];self.status=status
            def log(self,*args,**kwargs):pass
            def tool(self,name,args,**kwargs):
                self.calls.append((name,args))
                if len(self.calls)==1:raise HTTPResponseError(self.status,'api/tool/papyrus','')
                return {'name':'ObjectReference'}
        session=Session(500)
        with patch('time.sleep'):
            self.assertEqual(api_contract.read_description(session,'ObjectReference'),
                             {'name':'ObjectReference'})
        self.assertEqual(len(session.calls),2)
        self.assertTrue(all(args['action']=='describe' for _,args in session.calls))
        for status in (400,401,403,404):
            session=Session(status)
            with self.assertRaises(HTTPResponseError):
                api_contract.read_description(session,'ObjectReference')
            self.assertEqual(len(session.calls),1)
    def test_repeated_server_failure_expires_without_marking_api_ready(self):
        from unittest.mock import patch
        from skyrim_autotest.runner import HTTPResponseError
        class Session:
            state={}
            def phase(self,*args):pass
            def log(self,*args,**kwargs):pass
            def tool(self,name,args,**kwargs):raise HTTPResponseError(500,'api/tool/papyrus','')
        session=Session()
        with patch('time.monotonic',side_effect=[0,0,16]), self.assertRaises(HTTPResponseError):
            api_contract.qualify(session,mobility=True)
        self.assertNotIn('livePapyrusApi',session.state)
    def test_qualification_failure_is_read_only_and_never_marks_api_ready(self):
        class Session:
            state={}
            def __init__(self):self.calls=[]
            def phase(self,*a):pass
            def tool(self,name,args,**kwargs):
                self.calls.append((name,args));return {'name':args['script'],'memberFunctions':[]}
        session=Session()
        with self.assertRaises(AssertionError):api_contract.qualify(session,mobility=True)
        self.assertTrue(all(name=='papyrus' and args['action']=='describe' for name,args in session.calls))
        self.assertNotIn('livePapyrusApi',session.state)
