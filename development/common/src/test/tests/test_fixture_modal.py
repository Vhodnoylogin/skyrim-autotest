"""Meaningful safety checks for delayed fixture startup menus; no game launch."""
import unittest
from unittest.mock import patch
from skyrim_autotest.startup_world import guard_fixture_modal

class FakeSession:
    def __init__(self,body,buttons):
        self.body=body;self.buttons=buttons;self.open=True;self.accepts=[]
        self.state={}
    def tool(self,name,args):
        if name=='papyrus':
            if args['action']=='describe':
                return {'name':'UI','globalFunctions':[
                    {'name':function,'params':[{'type':t} for t in types]}
                    for function,types in {'GetString':['string','string'],'GetInt':['string','string'],
                                           'GetBool':['string','string']}.items()]}
            function=args['function'];path=args['args'][1]
            if function=='GetString':
                return {'returned': self.body if path.endswith('.Message.text') else
                        'Button0' if path.endswith('._name') else self.buttons[0]}
            if function=='GetInt':return {'returned':len(self.buttons)}
            if function=='GetBool':return {'returned':False}
        if args['action']=='list':return {'messageBoxOpen':self.open}
        if args['action']=='describe':return {'bodyText':self.body,'buttons':self.buttons}
        if args['action']=='accept':
            self.accepts.append(args);self.open=False;return {'queued':True}
        raise AssertionError(args)
    def log(self,*args,**kwargs):pass

class WithStartupNotice(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch('skyrim_autotest.legacy_adapters.startup_notice',
                               side_effect=lambda body: 'test-notice' if body.startswith('Test provider ready') else None))



class FixtureModalTests(WithStartupNotice):
    def test_native_vr_notification_batches_only_typed_reads_and_rechecks_the_target(self):
        from skyrim_autotest.startup_world import accept_known_vr_modal
        class Batch(FakeSession):
            def tool(self, name, args):
                if name == 'papyrus':
                    raise AssertionError('Undeclared fallback')
                if name != 'gfx':
                    return super().tool(name, args)
                self.packet = args
                values = [self.body, 1.0, self.buttons[0], 'Button0', False]
                results = [dict(ok=True, truncated=False, value=v) for v in values]
                if self.failed:
                    results[-1]['truncated'] = True
                return dict(ok=True, results=results)

        for failed in (False, True):
            s = Batch('Подтверждение', ['Принять'])
            s.failed = failed
            s.state['devbenchFeatures'] = {'gfxBatch': True}
            modal = dict(bodyText=s.body, buttons=s.buttons)
            with patch('skyrim_autotest.startup_world.log_modal_queue', return_value={'available': False}):
                if failed:
                    with self.assertRaises(ValueError):
                        accept_known_vr_modal(s, modal, set())
                else:
                    accept_known_vr_modal(s, modal, set())
            self.assertEqual((s.packet['menu'], s.packet['op']), ('MessageBoxMenu', 'batch'))
            self.assertEqual([p['op'] for p in s.packet['ops']], ['get'] * 5)
            self.assertEqual(len(s.accepts), int(not failed))

    def test_native_answer_may_target_one_exact_box_behind_proved_closed_stale_view(self):
        class Stale(FakeSession):
            def tool(self,name,args):
                if name=='papyrus' and args.get('function')=='GetString' and args['args'][1].endswith('.Message.text'):
                    return {'returned':'Test provider ready: old closed box'}
                return super().tool(name,args)
        session=Stale('Test provider ready: new native box',['OK'])
        session.state['lastClosedStartupModal']={'bodyText':'Test provider ready: old closed box','buttons':['OK']}
        before=self.queue(['A'],session.body)
        with patch('skyrim_autotest.vr_probe.ensure_owned_focus'), \
             patch('skyrim_autotest.startup_world.log_modal_queue',return_value=before), \
             patch('skyrim_autotest.startup_world.time.monotonic',side_effect=[0,4,5,5.1]):
            self.assertTrue(guard_fixture_modal(session))
        self.assertEqual(len(session.accepts),1)
    def test_closed_character_view_needs_all_old_labels_and_one_exact_native_box(self):
        class CharacterView(FakeSession):
            def __init__(self, second):
                super().__init__('Test provider ready: current native', ['OK'])
                self.second = second
                self.state['lastClosedStartupModal'] = {'bodyText':'Finish and name?',
                                                        'buttons':['OK','Cancel']}
            def tool(self, name, args):
                if name=='papyrus' and args.get('action')=='call':
                    path=args['args'][1]; function=args['function']
                    if function=='GetInt': return {'returned':2}
                    if function=='GetString' and path.endswith('.Message.text'):
                        return {'returned':'Finish and name?'}
                    if function=='GetString' and 'Button1.ButtonText' in path:
                        return {'returned':self.second}
                return super().tool(name,args)
        for second, allowed in [('Cancel',True),('Unrelated choice',False)]:
            session=CharacterView(second); before=self.queue(['A'],session.body)
            with self.subTest(second=second), \
                 patch('skyrim_autotest.vr_probe.ensure_owned_focus'), \
                 patch('skyrim_autotest.startup_world.log_modal_queue',return_value=before), \
                 patch('skyrim_autotest.startup_world.time.monotonic',side_effect=[0,4,5,5.1]):
                if allowed: self.assertTrue(guard_fixture_modal(session))
                else:
                    with self.assertRaisesRegex(AssertionError,'does not match'):
                        guard_fixture_modal(session)
            self.assertEqual(len(session.accepts),1 if allowed else 0)
    def test_russian_ui_must_match_all_native_fields_in_one_encoding(self):
        from skyrim_autotest.startup_world import matches_ui

        native = ('Закончить и выбрать имя персонажа?', 'OK', 'Отмена')
        displayed = tuple(s.encode('utf8').decode('cp1251') for s in native)
        self.assertTrue(matches_ui(native, displayed))
        self.assertFalse(matches_ui(native, (*displayed[:2], native[2])))
        self.assertFalse(matches_ui(native, (*displayed[:2], 'Other')))
        self.assertFalse(matches_ui(native, (None, *displayed[1:])))

    def test_se_load_requires_exact_gmst_body_buttons_and_cancel_index_in_one_encoding(self):
        from skyrim_autotest import load_modal
        native = ('В данный момент активированы творения.', 'Да', 'Нет')
        settings = {key: key for key in load_modal.KEYS}
        settings[load_modal.CREATIONS_LOAD_KEY], settings['sYes'], settings['sNo'] = (
            field.encode('utf8').decode('cp1251') for field in native)
        dialog = dict(messageBoxOpen=True, bodyText=native[0], buttons=list(native[1:]), cancelIndex=-1)
        self.assertEqual(load_modal._recognized(dialog, settings)['kind'], 'creations-achievements')
        for change in [dict(bodyText=native[0]+'?'), dict(buttons=[settings['sYes'], native[2]]),
                       dict(buttons=list(reversed(native[1:]))), dict(cancelIndex=1), dict(messageBoxOpen=False)]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                load_modal._recognized(dict(dialog, **change), settings)

    def test_delayed_visible_text_is_read_only_until_matching_native_identity(self):
        class Delayed(FakeSession):
            reads=0
            def tool(self,name,args):
                if name=='papyrus' and args.get('function')=='GetString' and args['args'][1].endswith('.Message.text'):
                    self.reads+=1
                    return {'returned':'Previous notice' if self.reads==1 else self.body}
                if name=='menu' and args['action']=='accept':
                    if self.reads<2:raise AssertionError('Premature answer before visible identity')
                return super().tool(name,args)
        session=Delayed('Test provider ready',['OK'])
        with patch('skyrim_autotest.vr_probe.ensure_owned_focus'),patch('skyrim_autotest.startup_world.time.sleep'):
            self.assertTrue(guard_fixture_modal(session))
        self.assertEqual(session.reads,2)
        self.assertEqual(len(session.accepts),1)
    def test_realm_begin_requires_exact_body_button_and_fresh_character_world(self):
        from skyrim_autotest.startup_world import classify_startup_modal
        modal={'bodyText':'You find yourself someplace unknown... Somewhere outside of time and space.',
               'buttons':['Begin'],'cancelIndex':-1}
        session=FakeSession(modal['bodyText'],modal['buttons'])
        session.state={'newGameStarted':True,'characterCreationCompleted':True}
        with patch.object(session,'tool',return_value={'playerLoaded':True,'cell':{'editorId':'RealmLorkhan'}}):
            self.assertEqual(classify_startup_modal(session,modal),'realm-new-game-begin')
            session.state['gameplayBootstrap']={'completed':True}
            self.assertIsNone(classify_startup_modal(session,modal))
            session.state.pop('gameplayBootstrap')
            self.assertIsNone(classify_startup_modal(session,{**modal,'buttons':['Continue']}))
        with patch.object(session,'tool',return_value={'playerLoaded':True,'cell':{'editorId':'Other'}}):
            self.assertIsNone(classify_startup_modal(session,modal))

    def se_realm(self, recheck=None, closed=None, acknowledgement=None):
        # Retained TEST SE 20261121-130225-219d96 menu and scene replies.
        body = 'You find yourself someplace unknown... Somewhere outside of time and space.'
        blocked_by = [{'name': 'MessageBoxMenu', 'hint': 'menu action=describe to read it, then menu action=accept '
                                                        'index=N (close does not dismiss a message box)'}]
        modal = {'bodyText': body, 'buttons': ['Begin'], 'cancelIndex': -1,
                 'messageBoxOpen': True, 'blockedBy': blocked_by}
        session = FakeSession(body, modal['buttons'])
        session.state.update(configuration={'game_edition': 'se'}, newGameStarted=True,
                             characterCreationCompleted=True)
        calls = []

        def tool(name, args):
            calls.append((name, args))
            if name == 'inspect' and args == {'kind': 'scene'}:
                return {'playerLoaded': True, 'cell': {'editorId': 'RealmLorkhan', 'formId': '0x0701A5C6'}}
            if name != 'menu':
                raise AssertionError('SE Realm modal requires no Papyrus UI beyond the native description')
            if args['action'] == 'list':
                if session.accepts:
                    return closed if closed is not None else {'messageBoxOpen': False, 'openMenus': ['HUD Menu']}
                return {'messageBoxOpen': True, 'openMenus': ['HUD Menu', 'Cursor Menu', 'MessageBoxMenu']}
            if args['action'] == 'describe':
                count = calls.count((name, args))
                return {**modal, **recheck} if count > 1 and recheck else modal
            if args == {'action': 'accept', 'index': 0}:
                session.accepts.append(args)
                return acknowledgement if acknowledgement is not None else {**args, 'queued': True}
            raise AssertionError(args)

        session.tool = tool
        return session, calls

    def test_se_realm_uses_exact_native_description_and_verified_closure(self):
        session, calls = self.se_realm()
        with patch('skyrim_autotest.startup_world.log_modal_queue', side_effect=AssertionError('VR diagnostic used in SE')):
            self.assertTrue(guard_fixture_modal(session))
        self.assertEqual(calls, [
            ('menu', {'action': 'list'}), ('menu', {'action': 'describe'}), ('inspect', {'kind': 'scene'}),
            ('menu', {'action': 'describe'}), ('menu', {'action': 'accept', 'index': 0}), ('menu', {'action': 'list'}),
        ])
        self.assertTrue(session.state['realmStartupAcknowledged'])

    def test_se_realm_refuses_changed_or_closed_target_before_answer(self):
        for change in ({'buttons': ['Continue']}, {'buttons': ['Begin', 'Cancel']},
                       {'cancelIndex': 0}, {'messageBoxOpen': False}, {'bodyText': 'Different notice'}):
            with self.subTest(change=change):
                session, _ = self.se_realm(recheck=change)
                with self.assertRaisesRegex(AssertionError, 'no answer sent'):
                    guard_fixture_modal(session)
                self.assertEqual(session.accepts, [])

    def test_se_realm_does_not_treat_acknowledgement_or_incomplete_menu_as_closure(self):
        for closed in ({'openMenus': []}, {'messageBoxOpen': False, 'openMenus': ['MessageBoxMenu']}):
            with self.subTest(closed=closed):
                session, _ = self.se_realm(closed=closed)
                with patch('skyrim_autotest.startup_world.time.monotonic', side_effect=[0, 0, 4]), \
                     patch('skyrim_autotest.startup_world.time.sleep'):
                    with self.assertRaisesRegex(AssertionError, 'did not close'):
                        guard_fixture_modal(session)
                self.assertEqual(session.accepts, [{'action': 'accept', 'index': 0}])
                self.assertNotIn('realmStartupAcknowledged', session.state)

    def test_se_realm_refuses_unconfirmed_or_wrong_ack_now_without_repeating(self):
        for reply in ({'queued': True}, {'action': 'accept', 'index': False, 'queued': True},
                      {'action': 'accept', 'index': 0, 'queued': False}):
            with self.subTest(reply=reply):
                session, calls = self.se_realm(acknowledgement=reply)
                with self.assertRaisesRegex(AssertionError, 'lacks a matching queue confirmation'):
                    guard_fixture_modal(session)
                self.assertEqual(session.accepts, [{'action': 'accept', 'index': 0}])
                self.assertEqual(calls[-1], ('menu', {'action': 'accept', 'index': 0}))
                self.assertNotIn('realmStartupAcknowledged', session.state)

    def queue(self, ids, body='Test provider ready'):
        return {'available':True,'depth':len(ids),
                'queued':[{'id':i,'bodyText':body,'buttons':['OK']} for i in ids]}
    def test_two_identical_notifications_each_answered_once_then_menu_closes(self):
        class Duplicate(FakeSession):
            def tool(self,name,args):
                if name=='menu' and args['action']=='accept':
                    self.accepts.append(args);self.open=len(self.accepts)<2;return {'queued':True}
                return super().tool(name,args)
        session=Duplicate('Test provider ready',['OK'])
        with patch('skyrim_autotest.vr_probe.ensure_owned_focus'), \
                patch('skyrim_autotest.startup_world.log_modal_queue',side_effect=[
                    self.queue(['A','B']),self.queue(['A']),self.queue(['A']),self.queue([])]):
            self.assertTrue(guard_fixture_modal(session))
        self.assertEqual(len(session.accepts),2)
        self.assertFalse(session.open)
    def test_unknown_next_notification_is_collected_without_answer(self):
        class UnknownNext(FakeSession):
            def tool(self,name,args):
                if name=='menu' and args['action']=='accept':
                    self.accepts.append(args);self.body='Unknown choice';return {'queued':True}
                return super().tool(name,args)
        session=UnknownNext('Test provider ready',['OK'])
        before=self.queue(['A'],'Unknown choice');before['queued']+=self.queue(['B'])['queued'];before['depth']=2
        with patch('skyrim_autotest.vr_probe.ensure_owned_focus'), \
                patch('skyrim_autotest.startup_world.log_modal_queue',side_effect=[before,self.queue(['A'],'Unknown choice')]):
            with self.assertRaisesRegex(AssertionError,'unclassified modal'):
                guard_fixture_modal(session)
        self.assertEqual(len(session.accepts),1)
    def test_unchanged_native_identity_does_not_allow_a_second_answer(self):
        class StillOpen(FakeSession):
            def tool(self,name,args):
                if name=='menu' and args['action']=='accept':
                    self.accepts.append(args);return {'queued':True}
                return super().tool(name,args)
        session=StillOpen('Test provider ready',['OK'])
        with patch('skyrim_autotest.vr_probe.ensure_owned_focus'), \
                patch('skyrim_autotest.startup_world.log_modal_queue',return_value=self.queue(['A'])), \
                patch('skyrim_autotest.startup_world.time.monotonic',side_effect=[0,0,4]), \
                patch('skyrim_autotest.startup_world.time.sleep'):
            with self.assertRaisesRegex(AssertionError,'did not close'):
                guard_fixture_modal(session)
        self.assertEqual(len(session.accepts),1)
    def test_late_known_message_is_closed_with_exact_body(self):
        session=FakeSession('Test provider ready: fixture startup',['OK'])
        with patch('skyrim_autotest.startup_world.time.sleep'), patch('skyrim_autotest.vr_probe.ensure_owned_focus'):
            self.assertTrue(guard_fixture_modal(session))
        self.assertEqual(session.accepts,[{'action':'accept','index':0}])
        self.assertFalse(guard_fixture_modal(session))
    def test_unknown_or_choice_prompt_is_not_accepted(self):
        for body,buttons in [('Unknown confirmation',['OK']),('Test provider ready',['Yes','No'])]:
            with self.subTest(body=body,buttons=buttons):
                session=FakeSession(body,buttons)
                with self.assertRaisesRegex(AssertionError,'unclassified modal'):guard_fixture_modal(session)
                self.assertEqual(session.accepts,[])
    def test_changed_visible_body_cannot_answer_a_different_window(self):
        class Changed(FakeSession):
            def tool(self,name,args):
                if name=='papyrus' and args.get('function')=='GetString' and args['args'][1].endswith('.Message.text'):
                    return {'returned':'Different dialog'}
                return super().tool(name,args)
        session=Changed('Test provider ready',['OK'])
        with self.assertRaisesRegex(AssertionError,'does not match'):
            guard_fixture_modal(session)
        self.assertEqual(session.accepts,[])
    def test_queued_ack_is_not_closure_and_answer_is_not_replayed(self):
        class StillOpen(FakeSession):
            def tool(self,name,args):
                if name=='menu' and args['action']=='accept':
                    self.accepts.append(args);return {'queued':True}
                return super().tool(name,args)
        session=StillOpen('Test provider ready',['OK'])
        with patch('skyrim_autotest.vr_probe.ensure_owned_focus'), \
                patch('skyrim_autotest.startup_world.time.monotonic',side_effect=[0,0,4]), \
                patch('skyrim_autotest.startup_world.time.sleep'):
            with self.assertRaisesRegex(AssertionError,'did not close'):
                guard_fixture_modal(session)
        self.assertEqual(session.accepts,[{'action':'accept','index':0}])
        self.assertTrue(session.open)

if __name__=='__main__':unittest.main()


class NativeModalRoutingTests(WithStartupNotice):
    def test_known_native_notice_requires_no_os_focus_or_keyboard(self):
        session=FakeSession('Test provider ready',['OK'])
        with patch('skyrim_autotest.vr_probe.ensure_owned_focus',side_effect=AssertionError('OS focus must not be requested')):
            self.assertTrue(guard_fixture_modal(session))
        self.assertEqual(len(session.accepts),1)
