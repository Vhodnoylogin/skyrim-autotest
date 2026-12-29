"""MO2 packages with explicit game selection and no nested downloads."""
import hashlib
from io import BytesIO
import json
from pathlib import PurePosixPath
from xml.etree import ElementTree as ET
from zipfile import ZipFile


EDITIONS = {'se': 'Special Edition / Anniversary Edition', 'vr': 'Skyrim VR'}
# Published, game-tested 0.6.0 observers. Both editions must be verified before
# sharing any payload. In particular, never merge or rewrite their CBPC pins.
OBSERVERS = {
    'Geometry': ('1.1.1', 'Meshes, skin weights, bones and vertex samples.',
                 '32a9aacae8d6d72c0afa83b686d5712e616df7abc9fd2c2fb17d8f684bf58272',
                 'b9a25ef9087f880e03ad27cabcb1601d24b3fcc36988c395d9f5a6c6bec7bf66'),
    'Havok': ('1.2.0', 'Collision bodies and contact observations.',
              'd2c2786c491983fe57001ce9370b6cb7eccbc7fb5a462097aa300cd792cbf718',
              '0759a3d908a68cf4c2f78bd7ee4fe02fcf8c8cfc89871acc9e399ca74c47d435'),
    'CBPC': ('1.1.0', 'Requires the matching CBPC build with collision event reporting.',
             '660ed6f282a51359cebff5b2584884ec572a6bf9a3c76257204d30a8fab72d07',
             '91bff00654db8dfb1695d1b9e8e078446e953e9523bb982200da8fbb90b84b5d'),
    'FSMP': ('1.1.0', 'Bodies, constraints and simulation steps. Requires compatible Faster HDT-SMP.',
             '0c1c4334ead9c3559f0c354463292fb0850f835f9b92d82b4c33b62af681c127',
             'b74cde6207ad5b8806e5efd0a9205fe0dfc80a2e1ef15fe115564b4baee7d9e1'),
}


def _xml(root):
    ET.indent(root)
    return ET.tostring(root, encoding='utf-8', xml_declaration=True)


def _group(steps, step, name, mode, visible=None):
    entry = ET.SubElement(steps, 'installStep', name=step)
    if visible:
        test = ET.SubElement(entry, 'visible', operator='And')
        ET.SubElement(test, 'flagDependency', flag='edition', value=visible)
    group = ET.SubElement(ET.SubElement(entry, 'optionalFileGroups', order='Explicit'),
                          'group', name=name, type=mode)
    return ET.SubElement(group, 'plugins', order='Explicit')


def _folder(files, source):
    ET.SubElement(files, 'folder', source=source, destination='', priority='0')


def _option(group, name, description, folders, edition=None):
    option = ET.SubElement(group, 'plugin', name=name)
    ET.SubElement(option, 'description').text = description
    if folders:
        files = ET.SubElement(option, 'files')
        for folder in folders:
            _folder(files, folder)
    if edition:
        ET.SubElement(ET.SubElement(option, 'conditionFlags'), 'flag', name='edition').text = edition
    ET.SubElement(ET.SubElement(option, 'typeDescriptor'), 'type', name='Optional')


def _metadata(name, version, module):
    info = ET.Element('fomod')
    for field, value in [('Name', name), ('Author', 'Vhodnoylogin'), ('Version', version), ('Id', '194830'),
                         ('Website', 'https://www.nexusmods.com/skyrimspecialedition/mods/194830')]:
        ET.SubElement(info, field).text = value
    return {'fomod/info.xml': _xml(info), 'fomod/ModuleConfig.xml': _xml(module)}


def _module(name):
    config = ET.Element('config', {'xmlns:xsi': 'http://www.w3.org/2001/XMLSchema-instance',
                                   'xsi:noNamespaceSchemaLocation': 'http://qconsulting.ca/fo3/ModConfig5.0.xsd'})
    ET.SubElement(config, 'moduleName').text = name
    return config


def _split(payload, packages, label):
    """Hoist identical files. A change in one edition never alters the other."""
    left, right = packages['se'], packages['vr']
    common = {k for k in left.keys() & right.keys() if left[k] == right[k]}
    folders = {}
    for edition, entries in packages.items():
        folders[edition] = []
        for kind, names in (('00 Common', common), ('10 ' + edition.upper(), entries.keys() - common)):
            if names:
                folder = (kind + '/' + label).rstrip('/')
                folders[edition].append(folder)
                for name in names:
                    key = folder + '/' + name
                    if payload.setdefault(key, entries[name]) != entries[name]:
                        raise ValueError('Conflicting payload: ' + key)
    return folders


def core(packages, version):
    title = 'Skyrim Autotest'
    data = {}
    folders = _split(data, packages, '')
    mod = _module(title)
    _folder(ET.SubElement(mod, 'requiredInstallFiles'), '00 Common')
    group = _group(ET.SubElement(mod, 'installSteps', order='Explicit'),
                   'Game edition', 'Choose the game for this MO2 instance', 'SelectExactlyOne')
    for edition, label in EDITIONS.items():
        details = ('Steam Skyrim SE / AE 1.7.104.0 with SKSE64.' if edition == 'se'
                   else 'Steam Skyrim VR 1.4.15.0 with SKSEVR and SteamVR.')
        _option(group, label, details, [f for f in folders[edition] if f != '00 Common'])
    data.update(_metadata(title, version, mod))
    return data


def original(directory, plugin, edition):
    version, _, se, vr = OBSERVERS[plugin]
    filename = f'Skyrim-Autotest-{plugin}-{edition.upper()}-{version}.zip'
    raw = (directory / filename).read_bytes()
    if hashlib.sha256(raw).hexdigest() != (se if edition == 'se' else vr):
        raise ValueError('Unexpected observer archive: ' + filename)
    with ZipFile(BytesIO(raw)) as archive:
        files = {name: archive.read(name) for name in archive.namelist()}
    manifest = json.loads(files[f'SKSE/AutotestPlugins/autotest.{plugin.lower()}.{edition}.json'])
    sample = manifest['exports']['sample']
    dll = f'Autotest{plugin}.dll'
    evidence = {'basename': dll, 'sha256': hashlib.sha256(files['SKSE/Plugins/' + dll]).hexdigest()}
    if sample['providerModule'] != evidence or manifest['version'] != version or edition not in manifest['editions']:
        raise ValueError('Observer manifest mismatch: ' + filename)
    return files


def physics(directory, version):
    title = 'Skyrim Autotest - Physics'
    data = {}
    mappings = {name: _split(data, {ed: original(directory, name, ed) for ed in EDITIONS}, name)
                for name in OBSERVERS}
    mod = _module(title)
    steps = ET.SubElement(mod, 'installSteps', order='Explicit')
    game = _group(steps, 'Game edition', 'Use the same edition as the installed core', 'SelectExactlyOne')
    for ed, label in EDITIONS.items():
        _option(game, label, 'Install the observer manifests for ' + label + '.', [], ed)
        plugins = _group(steps, label + ' observers', 'Choose only the observers needed by this test',
                         'SelectAtLeastOne', visible=ed)
        for name, (plugin_version, description, *_) in OBSERVERS.items():
            _option(plugins, name + ' ' + plugin_version, description, mappings[name][ed])
    data.update(_metadata(title, version, mod))
    return data


def validate(entries):
    """Reject interpreter payloads, shell launchers, nested archives and ambiguous paths."""
    names = set()
    for name, raw in entries.items():
        path = PurePosixPath(name)
        if (name.casefold() in names or path.is_absolute() or '..' in path.parts or '\\' in name
                or ':' in name or str(path) != name):
            raise ValueError('Ambiguous package member: ' + name)
        names.add(name.casefold())
        if (path.suffix.lower() not in {'.py', '.h', '.md', '.xml', '.txt', '.json', '.dll', ''}
                or path.name.lower().startswith('python') or 'python' in name.lower().split('/')
                or raw.startswith((b'PK\x03\x04', b'PK\x05\x06', b'7z\xbc\xaf\x27\x1c', b'Rar!'))
                or raw.startswith(b'MZ') and path.suffix.lower() != '.dll'):
            raise ValueError('Unexpected executable or archive in payload: ' + name)
