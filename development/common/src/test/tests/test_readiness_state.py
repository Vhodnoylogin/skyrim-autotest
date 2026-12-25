import unittest
from skyrim_autotest.readiness_state import world_loaded, gameplay_ready, menus_block_gameplay


class ReadinessTests(unittest.TestCase):
    def test_typed_cell_and_exact_expected_world(self):
        for cell in (None, '', False, 123, [], 'VRPlayroom01', 'wrong cell'):
            with self.subTest(cell=cell):
                self.assertFalse(world_loaded({'playerLoaded':True,'cell':{'editorId':cell}}))
        scene={'playerLoaded':True,'cell':{'editorId':'QASmoke'}}
        self.assertTrue(world_loaded(scene,'QASmoke'));self.assertFalse(world_loaded(scene,'Other'))
        self.assertFalse(world_loaded({'playerLoaded':1,'cell':{'editorId':'QASmoke'}}))

    def test_malformed_menu_records_are_unavailable_without_exception(self):
        good={'messageBoxOpen':False,'openMenus':[],'menuStates':[]}
        self.assertTrue(gameplay_ready({'playerLoaded':True,'cell':{'editorId':'QASmoke'}},good))
        for value in (None,{},dict(good,messageBoxOpen=0),dict(good,openMenus=[[]]),
                      dict(good,openMenus=['HUD'],menuStates=[{'name':[]}]),
                      dict(good,openMenus=['HUD','HUD'],menuStates=[{'name':'HUD'},{'name':'HUD'}])):
            with self.subTest(value=value):self.assertTrue(menus_block_gameplay(value))

    def test_real_modal_blocks_and_nonblocking_overlay_does_not(self):
        row=dict(name='Overlay',available=True,alwaysOpen=True,pausesGame=False,
                 modal=False,usesCursor=False,usesMenuContext=False,freezeFramePause=False)
        menus=dict(messageBoxOpen=False,openMenus=['Overlay'],menuStates=[row])
        self.assertFalse(menus_block_gameplay(menus))
        row['modal']=True;self.assertTrue(menus_block_gameplay(menus))

    def test_allowed_menu_never_hides_another_or_ambiguous_blocker(self):
        menu = 'InventoryMenu'
        obs = dict(menuObservationContract='official-menu-blockedBy', openMenus=['HUD Menu', menu],
                   blockedBy=[dict(name=menu)], messageBoxOpen=False)
        self.assertTrue(menus_block_gameplay(obs))
        self.assertFalse(menus_block_gameplay(obs, allowed=menu, required=True))
        for change in (dict(openMenus=[menu, menu]), dict(openMenus=['HUD Menu']),
                       dict(blockedBy=[dict(name=menu)] * 2), dict(blockedBy=[dict(name='Console')]),
                       dict(openMenus=[menu, 'Console']), dict(messageBoxOpen=True)):
            self.assertTrue(menus_block_gameplay({**obs, **change}, allowed=menu))
        self.assertTrue(menus_block_gameplay(dict(obs, blockedBy=[]), allowed=menu, required=True))

    def test_optional_inventory_still_requires_complete_legacy_flags(self):
        row = dict(name='InventoryMenu', available=True, alwaysOpen=False, pausesGame=True,
                   modal=False, usesCursor=True, usesMenuContext=True, freezeFramePause=False)
        menus = dict(messageBoxOpen=False, openMenus=['InventoryMenu'], menuStates=[row])
        self.assertFalse(menus_block_gameplay(menus, allowed='InventoryMenu'))
        row.pop('modal')
        self.assertTrue(menus_block_gameplay(menus, allowed='InventoryMenu'))
        row['available'] = False
        self.assertTrue(menus_block_gameplay(menus, allowed='InventoryMenu', required=True))
