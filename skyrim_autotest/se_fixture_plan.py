"""Pure capacity check for literal SE gameplay steps in one fresh attempt.

This describes the executor's retained tag budget, not available engine actors,
live state, launch authority, or successful future attacks. Other fixture APIs
have separate ownership ledgers and are deliberately outside this check.
"""

from .se_gameplay import DOMAIN, MAX_FIXTURE_TAGS, validate


def _invalidates(args, request):
    operation, action = args.get('operation'), request.get('action')
    owned = request.get('scope') == 'owned-disposable-profile'
    return ((owned and operation == 'input.perform' and action in ('load_game', 'restart_game'))
            or (owned and operation == 'object.perform' and action == 'restart_with_fixture_subject_settings')
            or (operation == 'object.perform' and request.get('domain') == 'save-state'
                and action == 'load-owned-disposable-once'))


def plan(scenario):
    """Reject only deterministic conflicts in the declared SE fixture/attack path.

    Call after structural scenario validation and only for the SE edition. The
    declarative scenario precedes the optional interactive phase. Save loads and
    owned game restarts invalidate usable targets without releasing retained tags.
    """
    records, generation, attacks = {}, 0, 0
    for section in ('steps', 'postSteps'):
        for index, step in enumerate(scenario.get(section, [])):
            if step.get('tool') != 'platform':
                continue
            args = step.get('args', {})
            request = args.get('request', {})
            if _invalidates(args, request):
                generation += 1
                continue
            action = request.get('action')
            if request.get('domain') != DOMAIN or action not in (
                    'create-pickup-fixture', 'create-combat-fixture', 'attack'):
                continue
            validate(args.get('operation'), request)
            location = f'{section}[{index}]'
            if action != 'attack':
                tag = request['referenceTag' if action == 'create-pickup-fixture' else 'actorTag']
                if tag in records:
                    raise ValueError(f'SE fixture plan repeats creation tag {tag!r} at {location}; tags are retained for the whole attempt')
                if len(records) >= MAX_FIXTURE_TAGS:
                    raise ValueError(f'SE fixture plan exceeds maxFixtureTags={MAX_FIXTURE_TAGS} at {location}; pickup and combat tags share this budget')
                records[tag] = {'combat': action == 'create-combat-fixture', 'generation': generation, 'attacked': False}
                continue
            tag = request['actorTag']
            record = records.get(tag)
            if record is None or not record['combat']:
                raise ValueError(f'SE attack at {location} needs an earlier same-attempt combat fixture for {tag!r}')
            if record['generation'] != generation:
                raise ValueError(f'SE attack at {location} uses combat tag {tag!r} invalidated by an owned load or restart')
            if record['attacked']:
                raise ValueError(f'SE attack at {location} repeats combat tag {tag!r}; maxAttacksPerCombatTag=1 and attempted input is never replayed')
            record['attacked'] = True
            attacks += 1
    return {'schemaVersion': 1, 'scope': 'one-fresh-executor-attempt',
            'basis': 'Projected declared SE gameplay tags; loads and restarts do not replenish this attempt budget',
            'maxFixtureTags': MAX_FIXTURE_TAGS, 'plannedFixtureTags': len(records),
            'remainingFixtureTags': MAX_FIXTURE_TAGS - len(records), 'maxAttacksPerCombatTag': 1,
            'plannedAttacks': attacks,
            'unusedCurrentWorldCombatTags': sorted(tag for tag, row in records.items()
                                                  if row['combat'] and row['generation'] == generation and not row['attacked']),
            'testingPerformed': False}
