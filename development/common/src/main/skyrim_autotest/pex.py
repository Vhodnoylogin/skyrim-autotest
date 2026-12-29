"""Read Skyrim PEX declarations without asking the VM to stringify object arrays."""
import base64

from .api_contract import supports
from .pex_format import OPERANDS, declarations
from .session_guard import Blocked

# The SE and VR SKSE scripts declaring object-array arguments or results.
ARRAY_CLASSES = {s.casefold(): s for s in (
    'Actor ActorValueInfo Form FormList GameData Ingredient MagicEffect ObjectReference '
    'Potion Quest Scroll SpawnerTask Spell Utility WornObject').split()}


def routed_script(state, args):
    if args.get('action') != 'describe':
        return
    name = args.get('script')
    if not isinstance(name, str) or '\0' in name:
        raise Blocked('Expected a script class name')
    if script := ARRAY_CLASSES.get(name.casefold()):
        if supports(state, 'scriptFiles'):
            if set(args) != {'action', 'script'}:
                raise Blocked('PEX description requires only action and script')
            return script
        if str(state.get('devbenchVersion')).split('+')[0] == '1.43.0':
            raise Blocked('Unsafe VM array metadata on DevBench 1.43.0 requires files.read data/base64')


def describe(script, fetch):
    path = f'Scripts/{script}.pex'
    reply = fetch(dict(action='read', root='data', path=path, encoding='base64'))
    try:
        if (not isinstance(reply, dict) or reply.get('root') != 'data' or reply.get('path') != path
                or reply.get('encoding') != 'base64' or type(reply.get('bytes')) is not int
                or not 0 < reply['bytes'] <= 1024 * 1024 or not isinstance(reply.get('content'), str)
                or len(reply['content']) != 4 * ((reply['bytes'] + 2) // 3) or reply.get('error') or reply.get('isError')):
            raise ValueError('invalid DevBench files.read result')
        data = base64.b64decode(reply['content'], validate=True)
        if len(data) != reply['bytes']:
            raise ValueError('incomplete script')
        return declarations(data, script)
    except (ValueError, IndexError) as error:
        raise Blocked(f'Cannot verify {path} through DevBench files.read: {error}') from error
