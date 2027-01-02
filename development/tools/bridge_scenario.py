"""Emit the disposable native Bridge acceptance scenario. No manager or game access."""
import argparse
import json


def scenario(edition, mode):
    cell, form = {'se': ('QASmoke', '0x00032AE7'), 'vr': ('RealmLorkhan', '0x0601A5C6')}[edition]
    if mode not in ('agent', 'script'):
        raise ValueError('Select script or agent')
    steps = []
    result = dict(schemaVersion=1, name=f'{edition.upper()} Bridge {mode} acceptance',
                  requireSaveCustody=True, cell=cell, steps=steps)
    if edition == 'vr':
        result['startMode'] = 'new-game'

    def step(name, tool, args, expected, timeout=15):
        checks = [{'path': path, 'equals': value} for path, value in expected.items()]
        steps.append({'name': name, 'tool': tool, 'args': args, 'assert': checks, 'timeout': timeout})

    step('Confirm the initial cell', 'inspect', {'kind': 'scene'},
         {'playerLoaded': True, 'cell.editorId': cell, 'cell.formId': form})
    if mode == 'agent':
        return result

    item = dict(plugin='Skyrim.esm', localId='06F993', type='MISC')

    def inventory(count, change):
        request = dict(owner='player', item=item)
        if change:
            request.update(action='set_fixture_inventory_quantity', quantityItems=count)
        else:
            request.update(observation='inventory.quantity', units='items')
        step(f'{"Set" if change else "Verify restored"} firewood count of {count}', 'platform',
             dict(operation='object.perform' if change else 'world.read', request=request),
             {'inventory.quantity.items': count})

    def transition(action, tag):
        if action == 'save_game':
            checks = {'save.completed': True, 'save.ownedByAttempt': True, 'save.cell.editorId': cell,
                      'save.cell.formId': form}
        else:
            checks = {'lifecycle.worldReady': True, 'lifecycle.pidChanged': action == 'restart_game',
                      'lifecycle.generationChanged': True, 'lifecycle.oldReferenceTagsInvalidated': True,
                      'lifecycle.destinationCell.editorId': cell, 'lifecycle.destinationCell.formId': form}
        request = dict(action=action, scope='owned-disposable-profile', saveTag=tag)
        step(f'{action} {tag}', 'platform', dict(operation='input.perform', request=request), checks,
             {'save_game': 60, 'load_game': 120, 'restart_game': 180}[action])

    inventory(1, True)
    transition('save_game', 'first')
    inventory(2, True)
    transition('save_game', 'second')
    transition('load_game', 'first')
    inventory(1, False)
    transition('restart_game', 'second')
    inventory(2, False)
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('edition', choices=('se', 'vr'))
    parser.add_argument('mode', choices=('script', 'agent'))
    args = parser.parse_args()
    print(json.dumps(scenario(args.edition, args.mode), indent=2))
