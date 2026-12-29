"""Deadline, domain-neutral form resolution and current-world guard for platform clients."""
import copy
import time

from . import native


def require_owned_world(backend, game):
    from .interactive_bindings import BindingError
    state = backend.s.state
    if (not game or state.get("game") != game or not native.alive(game) or not state.get("testProfile") or
            state.get("gameplayBootstrap", {}).get("completed") is not True or
            type(state.get("ownedWorldGeneration")) is not int or state["ownedWorldGeneration"] <= 0):
        raise BindingError("Fixture operation requires the exact owned disposable gameplay world")
    backend.remaining()
    backend.guard_world()
    backend.remaining()


def owned_world(backend):
    state = backend.s.state
    game = copy.deepcopy(state.get('game'))
    require_owned_world(backend, game)
    return {'game': game, 'worldGeneration': state['ownedWorldGeneration'],
            'runId': state['id'], 'port': state['port']}


class PlatformClient:
    def __init__(self, session, deadline):
        self.s = session
        self.end = deadline

    def remaining(self):
        remaining = self.end - time.monotonic()
        if remaining <= 0: raise TimeoutError('Semantic operation deadline exhausted')
        return remaining

    def call(self, tool, args):
        return self.s.tool(tool, args, timeout=min(12, self.remaining()), deadline=self.end)

    def pap(self, script, function, values=None, target=None, *, fill_neutral=False):
        response = self._pap_response(script, function, values, target, fill_neutral=fill_neutral)
        if 'returned' not in response: raise ValueError('Papyrus return value unavailable')
        return response['returned']

    def _pap_response(self, script, function, values=None, target=None, *, fill_neutral=False):
        args = {'action': 'call', 'script': script, 'function': function, 'args': values or [],
                'timeoutMs': max(1, min(6000, int(self.remaining()*1000)))}
        if target: args['self'] = {'form': target}
        if fill_neutral: args['fillNeutral'] = True
        return self.call('papyrus', args)

    def pause(self, seconds):
        if seconds >= self.remaining(): raise TimeoutError('Insufficient operation time for settling')
        time.sleep(seconds)

    def pap_read_batch(self, calls):
        from .read_batch import execute
        return execute(self.s, calls, self.end)

    def resolve(self, spec):
        from . import runtime_items
        if runtime_items.selector(spec):return runtime_items.resolve(self,spec)
        observed = self.pap('Game', 'GetFormFromFile', [int(spec['localId'], 16), spec['plugin']])
        if not isinstance(observed, dict) or not observed.get('formId'):
            raise ValueError('Required form not resolved from installed plugin')
        if spec.get('type'):
            rows = self.call('inspect', {'kind': 'refs', 'formId': observed['formId']})['refs']
            if len(rows) != 1 or rows[0].get('formType') != spec['type']:
                raise ValueError('Resolved form has unexpected type')
        return observed['formId']

    def resolve_full_plugin_form(self, spec):
        from .plugin_forms import resolve_full_plugin_form

        def read_game(function, arguments):
            response = self._pap_response('Game', function, arguments)
            self.remaining()
            return response

        observed = resolve_full_plugin_form(read_game, spec['plugin'], spec['localId'])
        if spec.get('type'):
            rows = self.call('inspect', {'kind': 'refs', 'formId': observed['runtimeId']}).get('refs')
            self.remaining()
            if (not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict)
                    or str(rows[0].get('formId', '')).casefold() != observed['runtimeId'].casefold()
                    or rows[0].get('formType') != spec['type']):
                raise ValueError('Resolved full-plugin record has unexpected identity or type')
        return observed

    def item(self, reference):
        from .config import P
        if P.value.get('native_runtime_fixtures') is True:
            from .runtime_items import identity
            return identity(self,reference,reference=True)
        base = self.pap('ObjectReference', 'GetBaseObject', target=reference)
        if not isinstance(base, dict) or not base.get('formId'):
            raise ValueError('Reference base identity unavailable')
        fid = int(base['formId'], 16)
        if fid >> 24 >= 0xFE: raise ValueError('Dynamic/light base identity not supported by this qualified adapter')
        plugin = self.pap('Game', 'GetModName', [fid >> 24])
        if not isinstance(plugin, str) or not plugin: raise ValueError('Base plugin identity unavailable')
        return {'plugin': plugin, 'localId': f'{fid & 0xFFFFFF:06X}', 'runtimeId': base['formId']}

    def guard_world(self):
        """Initial bootstrap or a completed owned load establishes a guarded epoch."""
        state = self.s.state
        if state.get('probeObjectLive') is True:
            return self.s.validate_probe_reference(timeout=min(self.remaining(),3))
        # An attempted later load must never fall back to the earlier bootstrap.
        from .initial_world import completed_transition
        key, transition = completed_transition(state)
        from .owned_saves import Events,lifecycle
        try:
            events = Events(PlatformClient(self.s,min(self.end,time.monotonic()+3)),transition['cursor'], transition_key=key)
            batch = events.read()
            for event in batch:
                if event['topic'] != 'lifecycle':
                    continue
                name = lifecycle(event)
                if type(name) is not str or not name:
                    raise ValueError('Malformed native world lifecycle event')
                if name in ('preLoadGame', 'postLoadGame', 'newGame'):
                    raise ValueError('Later world transition invalidates current world lifecycle')
        except Exception:
            transition['worldInvalidated'] = True
            self.s.save()
            raise
        transition['cursor'] = events.cursor
        if 'world_observer' in state.get('configuration', {}).get('inspect_dependencies', {}):
            from .inspect_extension import retain_observer_lifecycle
            retain_observer_lifecycle(state, state['game'], state['ownedWorldGeneration'], batch)
        self.s.save()
        self.s.log('platform-current-world-validated',game=state['game'],generation=state['ownedWorldGeneration'],
                   port=state['port'],cursor=events.cursor,basis=key+' and contiguous native lifecycle; old probe remains invalid')
        return batch

    def tagged(self, req):
        self.guard_world()
        entry = self.s.state.get('platformReferences', {}).get(req['referenceTag'])
        if not entry or not entry.get('id'):
            raise ValueError('Reference tag is unavailable in this world generation')
        if 'incarnation' in entry and self.reference_incarnation(entry['id']) != entry['incarnation']:
            raise ValueError('Tagged held reference incarnation/session/generation changed')
        return entry['id']

    def reference_incarnation(self, ref):
        from . import actor_domain
        snapshot=self.call('inspect', {'kind':'world_observer','refs':[ref]})
        result, row, _ = actor_domain.anchor_result(snapshot, actor_domain.form(ref))
        if not row['loaded3D']:
            raise ValueError('Held reference incarnation unavailable')
        self.s.log('platform-held-reference-incarnation',reference=ref,incarnation=result,
                   sampleId=snapshot.get('sampleId'),basis='observed runtime handle/session/generation; sequential sampled identity')
        return result

    def xyz(self, target):
        from . import actor_domain
        return actor_domain.position(self.s.state, self.call, self.pap, target)
