"""Official SkyrimVR may present the creation UI without scene.cellLoaded."""
from copy import deepcopy
import unittest
from unittest.mock import Mock, patch

from skyrim_autotest import bootstrap, game_shutdown, runner


class CreationTransition(unittest.TestCase):
    def setUp(self):
        game = dict(pid=12, birth=500, path='SkyrimVR.exe')
        self.s = Mock(state=dict(game=game, id='run', port=8921, configuration=dict(game_edition='vr'),
                                 initialWorldTransition=dict(mode='new-game', cursorBefore=9, beforeGame=game)))
        self.before = dict(pid=12, port=8921, exe='SkyrimVR.exe', vr=True, frame=400,
                           playroom=dict(editorId='VRPlayroom01', formId='0x050008D4'))
        self.events = [dict(seq=seq, frame=411+seq, topic='menu', data=dict(name=name, opening=opening))
                       for seq, (name, opening) in enumerate([('Main Menu',False),('Loading Menu',True),
                                                           ('Loading Menu',False),('RaceSex Menu',True)], 11)]
        self.menus = dict(openMenus=['HUD Menu','RaceSex Menu','Cursor Menu'], messageBoxOpen=False,
                          menuObservationContract='official-menu-blockedBy', blockedBy=[dict(name='RaceSex Menu')])
        self.scene = dict(playerLoaded=True, cell=dict(editorId='RealmLorkhan', formId='0x0A01A5C6'))
        self.selection = dict(text='$NEW', index=1, disabled=False)
        self.after = dict(self.before, frame=500)

    def test_start_and_independent_recheck(self):
        self.s.tool.side_effect = [self.scene, self.menus, self.after, self.scene]
        with patch.object(runner.transport, 'request', return_value={'events':self.events}):
            bootstrap.wait_new_game_transition(self.s, 'QASmoke', self.selection, self.before, 10)
        proof = self.s.state['newGameStarted']
        self.assertFalse(proof['lifecycleNewGameObserved'])
        self.assertNotIn('gameplayBootstrap', self.s.state)
        self.assertTrue(bootstrap.verified_start(self.s.state, proof))
        for change in (
            lambda p: p['events'].pop(2),
            lambda p: p['events'][1].update(seq=17),
            lambda p: p['events'][2].update(frame=0),
            lambda p: p['events'][3]['data'].update(opening=False),
            lambda p: p['events'].append(dict(seq=15, frame=450, topic='scene.cellLoaded', data=dict(cell='Other'))),
            lambda p: p['events'].append(dict(seq=15, frame=450, topic='lifecycle', data=dict(event='preLoadGame'))),
            lambda p: p['initialMenus']['openMenus'].append('Foreign'),
            lambda p: p['initialMenus'].update(messageBoxOpen=True),
            lambda p: p['initialMenus'].update(blockedBy=[]),
            lambda p: p['initialScene'].update(playerLoaded=False),
            lambda p: p['vrCreation']['after'].update(pid=13),
            lambda p: p['vrCreation']['scene'].update(cell=dict(editorId='Other')),
            lambda p: p['vrCreation']['before'].update(playroom=dict(editorId='Other')),
            lambda p: p['selection'].update(text='$LOAD'),
        ):
            invalid = deepcopy(proof)
            change(invalid)
            self.assertFalse(bootstrap.verified_start(self.s.state, invalid))
        self.s.state['configuration']['game_edition'] = 'se'
        self.assertFalse(bootstrap.verified_start(self.s.state, proof))

    def test_ambiguous_startup_blocks_quit_commands(self):
        for response in (self.menus, {}, dict(self.menus, openMenus=['Unknown'])):
            self.s.tool.return_value = response
            self.assertTrue(game_shutdown.blocked_vr_startup(self.s))
        self.s.tool.side_effect = TimeoutError()
        self.assertTrue(game_shutdown.blocked_vr_startup(self.s))
        self.s.state['initialWorldTransition']['completed'] = True
        self.assertFalse(game_shutdown.blocked_vr_startup(self.s))
        self.assertEqual({c.args[0] for c in self.s.tool.call_args_list}, {'menu'})
