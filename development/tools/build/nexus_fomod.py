"""MO2 packages with explicit game selection and no nested downloads."""
import hashlib
from io import BytesIO
import json
from pathlib import PurePosixPath
from xml.etree import ElementTree as ET
from zipfile import ZipFile


EDITIONS = {'se': 'Special Edition / Anniversary Edition', 'vr': 'Skyrim VR'}
# SDK builds with API core discovery. Both editions must be verified before
# sharing any payload. In particular, never merge or rewrite their CBPC pins.
OBSERVERS = {
    'Geometry': ('1.1.4', 'Meshes, skin weights, bones and vertex samples.',
                 '60783a7b21d46c297ce4bce774937306eea109fdd840f7777f737ad236775fc1',
                 'fa6164a91be6032ec5996fd92ea64054988c21cf68ed994e556bd29d678853bf'),
    'Havok': ('1.2.3', 'Collision bodies and contact observations.',
              'b0ca2f7b6c5d94d710fb7da900adcaea6a6f751dca35b291a21a4f9b519c2065',
              'dffca51a6d8b59cf4bdc4b0857e6af08d887f067397374ae8258c6d6730f55da'),
    'CBPC': ('1.1.3', 'Requires the matching CBPC build with collision event reporting.',
             '6ea9849ffffd89c3bffc4ea18ff724dd3a2c869f7d1bc61d472a066e5bd8654e',
             '795bcb46cf49e3dcc1a7211e4391a4f3540f1393aa8d6fa1cfa7de62a172bce2'),
    'FSMP': ('1.1.3', 'Bodies, constraints and simulation steps. Requires compatible Faster HDT-SMP.',
             'ea725396261ef059229a09aef3af6b4fd01ef4da9661a5df5d688f7a3bd57321',
             '4499513e24f259fb499c997d77b0068239a1f827245ad1012856e24ea2f0bd36'),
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
    from skyrim_autotest import vr_driver
    vr_settings = {'SKSE/SkyrimAutotest/skyrim_autotest/' + vr_driver.DIRECTORY + '/' + name: pin
                   for name, pin in vr_driver.RESOURCES.items()}
    names = set()
    for name, raw in entries.items():
        path = PurePosixPath(name)
        if (name.casefold() in names or path.is_absolute() or '..' in path.parts or '\\' in name
                or ':' in name or str(path) != name):
            raise ValueError('Ambiguous package member: ' + name)
        names.add(name.casefold())
        if ((path.suffix.lower() not in {'.py', '.h', '.md', '.xml', '.txt', '.json', '.dll', ''}
             and vr_settings.get(name) != hashlib.sha256(raw).hexdigest())
                or path.name.lower().startswith('python') or 'python' in name.lower().split('/')
                or raw.startswith((b'PK\x03\x04', b'PK\x05\x06', b'7z\xbc\xaf\x27\x1c', b'Rar!'))
                or raw.startswith(b'MZ') and path.suffix.lower() != '.dll'):
            raise ValueError('Unexpected executable or archive in payload: ' + name)
