"""Native runtime item identities."""
import copy
import re
from .config import P


def tag(value):
    if not isinstance(value,str) or not re.fullmatch(r'[a-z][a-z0-9-]{0,63}',value):
        raise ValueError('Invalid runtime item tag')


def selector(value):
    if not isinstance(value,dict) or 'runtimeItemTag' not in value:return False
    if set(value)!={'runtimeItemTag','type'} or value['type']!='ALCH':
        raise ValueError('Runtime item requires exact tag and ALCH type')
    tag(value['runtimeItemTag']);return True


def identity(b,form,reference=False):
    if not isinstance(form,str) or not re.fullmatch(r'(?:0x)?[0-9a-fA-F]{1,8}',form) or int(form,16)==0:
        raise ValueError('Exact nonzero native form identity required')
    if P.value.get('native_runtime_fixtures') is not True:
        raise ValueError('Native runtime fixture provider is not configured/qualified')
    b.guard_world()
    raw=b.call('runtime_fixture',{'action':'identity','formId':form,'referenceBase':reference,
                                'timeoutMs':max(1,min(5000,int(b.remaining()*1000)))})
    item=raw.get('item',{})
    if (type(raw.get('schemaVersion')) is not int or raw['schemaVersion']!=1 or type(raw.get('pid')) is not int or raw['pid']!=b.s.state['game']['pid'] or
            raw.get('requestedFormId')!=f'0x{int(form,16):08X}' or type(raw.get('referenceBase')) is not bool or raw['referenceBase']!=reference or
            type(raw.get('frame')) is not int or raw['frame']<0 or not isinstance(item,dict) or
            not re.fullmatch(r'0x[0-9A-F]{8}',item.get('runtimeId','')) or
            type(item.get('runtimeCreated')) is not bool or not isinstance(item.get('sourceFiles'),list) or
            type(item.get('sourceFileCount')) is not int or item['sourceFileCount']!=len(item['sourceFiles']) or
            any(not isinstance(f,str) or not f for f in item['sourceFiles'])):
        raise ValueError('Native runtime form identity unavailable')
    fid=int(item['runtimeId'],16);dynamic=fid>>24==0xff;files=item['sourceFiles']
    if not reference and fid!=int(form,16):raise ValueError('Native provider returned a different base form')
    policy='absent' if not files else 'inherited-template-file' if dynamic else 'plugin-file'
    if (item['runtimeCreated']!=dynamic or item.get('sourceFilePolicy')!=policy or
            item.get('plugin')!=(files[0] if files else None) or
            (dynamic and item.get('localId') is not None)):
        raise ValueError('Inconsistent native runtime/source identity')
    b.guard_world();b.s.log('platform-native-item-identity',raw=raw,referenceBase=reference)
    return copy.deepcopy(item)


def resolve(b,spec):
    tag_name=spec['runtimeItemTag'];entry=b.s.state.get('runtimeItems',{}).get(tag_name)
    if (not entry or entry.get('status')!='completed' or entry.get('game')!=b.s.state.get('game') or
            entry.get('worldGeneration')!=b.s.state.get('ownedWorldGeneration',0)):
        raise ValueError('Runtime item tag unavailable in this exact owned world')
    observed=identity(b,entry['item']['runtimeId'])
    if observed!=entry['item'] or observed.get('formType')!='ALCH':
        raise ValueError('Runtime item identity changed; do not reuse stale tag')
    return observed['runtimeId']
