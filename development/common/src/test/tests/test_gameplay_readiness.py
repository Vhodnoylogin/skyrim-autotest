import copy
import unittest
from unittest.mock import patch
from skyrim_autotest import bootstrap, se_gameplay


class OrdinarySeMenuTests(unittest.TestCase):
    # The flagless response fields observed in the owned SE run 181811.
    menus = {'openMenus': ['HUD Menu'], 'messageBoxOpen': False,
             'menuObservationContract': 'official-menu-blockedBy'}

    def observe(self, menus, *, inventory=False):
        class Backend:
            def call(self, tool, args):
                if tool == 'menu' and args == {'action': 'list', 'includeFlags': True}:
                    return menus
                if tool == 'inventory_menu' and args == {}:
                    return {}  # A bare official provider has no typed Inventory sample.
                raise AssertionError('Unexpected menu request')

        return se_gameplay._menus(Backend(), inventory)

    def test_observed_official_hud_permits_ordinary_gameplay(self):
        self.assertEqual(self.observe(self.menus), (self.menus, False))

    def test_official_incomplete_or_blocking_menu_evidence_refuses(self):
        for change in ({'openMenus': ['HUD Menu', 'UnknownChoice']},
                       {'openMenus': ['HUD Menu', 'InventoryMenu']},
                       {'openMenus': ['HUD Menu', 'HUD Menu']},
                       {'messageBoxOpen': True}, {'messageBoxOpen': None},
                       {'blockedBy': [{'name': 'MessageBoxMenu'}]}, {'blockedBy': 'unknown'}):
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, 'blocked'):
                self.observe(dict(self.menus, **change))

    def test_inventory_and_unidentified_contracts_require_native_evidence(self):
        with self.assertRaisesRegex(ValueError, 'native InventoryMenu UI-queue observation'):
            self.observe(self.menus, inventory=True)
        with self.assertRaisesRegex(ValueError, 'native menu identities'):
            self.observe(dict(self.menus, menuObservationContract=None))


class Clock:
    now = 0
    def monotonic(self): return self.now
    def sleep(self, seconds): self.now += seconds


class Session:
    def __init__(self, menus=None, scene=None):
        self.calls = []
        self.menus = menus or dict(messageBoxOpen=False, openMenus=['WSActivateRollover'],
                                  menuStates=[dict(name='WSActivateRollover', available=True,
                                                   alwaysOpen=False, pausesGame=False, modal=False,
                                                   usesCursor=False, usesMenuContext=False,
                                                   freezeFramePause=False)])
        self.scene = scene or dict(playerLoaded=True, cell=dict(editorId='QASmoke'))
    def tool(self, tool, args, **kwargs):
        self.calls.append((tool, args))
        return copy.deepcopy(self.menus if tool == 'menu' else self.scene)
    def log(self, *args, **kwargs): pass


class ReadinessTests(unittest.TestCase):
    def run_ready(self, session, clock, deadline=12, cell='QASmoke'):
        with patch.object(bootstrap.time, 'monotonic', clock.monotonic), \
             patch.object(bootstrap.time, 'sleep', clock.sleep):
            return bootstrap.wait_gameplay_ready(session, cell, False, deadline=deadline)

    def test_native_nonblocking_overlay_allows_eight_second_stable_world(self):
        session, clock = Session(), Clock()
        self.run_ready(session, clock)
        self.assertEqual(clock.now, 8)
        self.assertTrue(all(a.get('includeFlags') is True for t,a in session.calls if t == 'menu'))

    def test_native_blocking_flags_and_unknown_flags_reject_readiness(self):
        for flag in ('pausesGame', 'modal', 'usesCursor', 'usesMenuContext', 'freezeFramePause', 'unknown'):
            with self.subTest(flag=flag):
                session = Session()
                if flag == 'unknown': del session.menus['menuStates'][0]['modal']
                else: session.menus['menuStates'][0][flag] = True
                with self.assertRaisesRegex(AssertionError, 'not ready'):
                    self.run_ready(session, Clock())

    def test_loaded_player_and_actual_nonempty_requested_cell_are_required(self):
        for scene in (dict(playerLoaded=1, cell=dict(editorId='QASmoke')),
                      dict(playerLoaded=True, cell={}),
                      dict(playerLoaded=True, cell=dict(editorId='VRPlayroom01')),
                      dict(playerLoaded=True, cell=dict(editorId='OtherCell'))):
            with self.subTest(scene=scene), self.assertRaisesRegex(AssertionError, 'not ready'):
                self.run_ready(Session(scene=scene), Clock())

    def test_late_native_pause_resets_stable_interval(self):
        session, clock = Session(), Clock()
        original = session.tool
        def tool(name, args, **kwargs):
            result = original(name, args)
            if name == 'menu': result['menuStates'][0]['pausesGame'] = 3 <= clock.now < 4
            return result
        session.tool = tool
        self.run_ready(session, clock, deadline=15)
        self.assertEqual(clock.now, 12)

    def test_exact_owned_message_still_requires_eight_seconds_after_closure(self):
        session, clock = Session(), Clock()
        original = session.tool
        seen = []
        def tool(name, args, **kwargs):
            result = original(name, args)
            if name == 'menu' and clock.now >= 3 and not seen:
                result['messageBoxOpen'] = True
            return result
        def answer():
            seen.append(clock.now)
            return True
        session.tool = tool
        with patch.object(bootstrap.time, 'monotonic', clock.monotonic), \
             patch.object(bootstrap.time, 'sleep', clock.sleep):
            bootstrap.wait_gameplay_ready(session, 'QASmoke', False, deadline=12, owned_modal=answer)
        self.assertEqual(seen, [3])
        self.assertEqual(clock.now, 11)

    def test_unmatched_owned_prompt_preserves_unknown_dialog_refusal(self):
        session = Session(dict(messageBoxOpen=True, openMenus=['MessageBoxMenu'],
                               bodyText='Unexpected', buttons=['yes', 'no']))
        with self.assertRaisesRegex(AssertionError, 'unclassified'):
            bootstrap.wait_gameplay_ready(session, 'QASmoke', False, owned_modal=lambda: False)
        self.assertFalse(any(a.get('action') == 'accept' for t, a in session.calls))

    def test_untargeted_readiness_restarts_when_observed_cell_changes(self):
        for first in ({'editorId': 'Helgen', 'formId': '0x00000001'},
                      {'editorId': 'RealmLorkhan', 'formId': '0x00000001'}):
            with self.subTest(first=first):
                session, clock = Session(), Clock()
                original = session.tool
                last = {'editorId': 'RealmLorkhan', 'formId': '0x01000800'}

                def tool(name, args, **kwargs):
                    result = original(name, args, **kwargs)
                    if name == 'inspect':
                        result['cell'] = first if clock.now < 3 else last
                    return result

                session.tool = tool
                scene, _ = self.run_ready(session, clock, cell=None)
                self.assertEqual(clock.now, 11)
                self.assertEqual(scene['cell'], last)

    def navigation(self, name='InventoryMenu'):
        session = Session()
        session.menus['openMenus'] = [name]
        session.menus['menuStates'][0].update(name=name,pausesGame=True)
        return session

    def test_known_navigation_is_closed_once_then_world_stable_verified(self):
        session, clock = self.navigation(), Clock()
        original=session.tool
        def tool(name,args, **kwargs):
            result=original(name,args)
            if name=='menu' and args['action']=='close':
                session.menus.update(openMenus=[],menuStates=[])
                return dict(queued=True)
            return result
        session.tool=tool
        self.run_ready(session,clock)
        self.assertEqual(sum(a.get('action')=='close' for t,a in session.calls),1)
        self.assertEqual(clock.now,8)

    def test_menu_close_ack_without_closure_never_replayed_or_ready(self):
        session=self.navigation()
        with self.assertRaisesRegex(AssertionError,'did not close'):
            self.run_ready(session,Clock())
        self.assertEqual(sum(a.get('action')=='close' for t,a in session.calls),1)

    def test_unknown_choice_is_not_hidden_and_loading_world_has_no_navigation_mutation(self):
        for name, scene in (('UnknownChoice',dict(playerLoaded=True,cell=dict(editorId='QASmoke'))),
                            ('InventoryMenu',dict(playerLoaded=False,cell=dict(editorId='QASmoke')))):
            session=self.navigation(name);session.scene=scene
            with self.subTest(name=name),self.assertRaisesRegex(AssertionError,'not ready'):
                self.run_ready(session,Clock())
            self.assertFalse(any(a.get('action')=='close' for t,a in session.calls))
