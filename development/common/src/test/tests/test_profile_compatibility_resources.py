"""In-memory regressions for the saved profile reader, independent of any installed mod."""
from collections import Counter
from io import BytesIO
from pathlib import Path
from struct import pack
import sys
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile
import zlib

TOOLS = Path(__file__).resolve().parents[4] / 'tools'
sys.path.insert(0, str(TOOLS))
from compatibility import archives, assets, configuration, declarations, interfaces
from compatibility import generation, links, members, meshes, packages, records, rules, vmad


def small(name):
    return pack('<H', len(name)) + name


def string(data):
    return pack('<I', len(data)) + data


def attach(cls, prop=b'', kind=1, value=b''):
    return (pack('<HHH', 5, 2, 1) + small(cls) + pack('<BH', 0, bool(prop))
            + (small(prop) + bytes([kind, 1]) + value if prop else b''))


def nif(*blocks):
    count = len(blocks)
    return (b'Gamebryo File Format, Version 20.2.0.7\n' + pack('<IBIII', 0x14020007, 1, 12, count, 100)
            + b'\x00' * 3 + pack('<H', 1) + string(b'BSShaderTextureSet')
            + bytes(count * 2) + b''.join(pack('<I', len(block)) for block in blocks)
            + bytes(12) + b''.join(blocks))


def textures(*slots):
    return pack('<I', len(slots)) + b''.join(map(string, slots))


class ResourceTests(unittest.TestCase):
    def setUp(self):
        self.rows = []

    def emit(self, level, code, subject, **data):
        self.rows.append(dict(level=level, code=code, subject=subject, **data))

    def test_vmad_examples_follow_source_bindings_even_when_aliases_are_reordered(self):
        from types import SimpleNamespace
        def quest(aliases, value):
            prop = vmad.Property('stage', 3, (pack('<I', value),))
            bindings = [vmad.Binding(f'alias:{n}', 'script', (prop,)) for n in aliases]
            return SimpleNamespace(kind='QUST', deleted=False, npc=None, attachments={'script'}, bindings=bindings)

        source = [5, 21, 4, 9, 7, 3, 6, 1, 8, 0, 2]
        patch_aliases = [n for n in reversed(source) if n != 21] + [42]
        chain = [('base.esp', quest(source, 1)), ('patch.esp', quest(patch_aliases, 2))]
        links.differences({('base.esp', 0x800): chain}, self.emit)
        row, = self.rows
        self.assertEqual((row['code'], row['count']), ('vmad_value_change', 10))
        self.assertEqual([item['scope'] for item in row['examples']],
                         [f'alias:{n}' for n in (5, 4, 9, 7, 3, 6, 1, 8)])

    def test_last_inferred_archive_wins_without_matching_digests(self):
        archive_names = ['p - textures.bsa', 'b.bsa', 'a.bsa', 'skyrim_vr - main.bsa', 'p.bsa']
        order = archives.inferred_order(['b.bsa', 'a.bsa'], set(archive_names),
                                        ['skyrimvr.esm', 'p.esp', 'b.esm'], vr=True, hints=archive_names)
        self.assertEqual(order, ['b.bsa', 'a.bsa', 'skyrim_vr - main.bsa', 'p.bsa', 'p - textures.bsa'])
        providers = {a: [dict(path=a, size=4, modifiedNs=0)] for a in order}
        with assets.Assets(providers, {}) as resource:
            for i, key in enumerate(order):
                resource.add(key, {'test.nif': i})
            with patch.object(resource, '_member', side_effect=lambda a, d: a.encode()):
                self.assertEqual(resource.archive_lookup('test.nif'), (zlib.crc32(order[-1].encode()), order[-1]))
                self.assertIsNone(resource.archive_lookup('absent.nif'))
                diff = dict(path='test.nif', original='changed', expectedOriginal=zlib.crc32(order[0].encode()))
                report = dict(manifests=[dict(differences=[diff])])
                resource.enrich(report)
                self.assertTrue(diff['lowerArchives'][order[0]]['matches'])
                self.assertEqual(report['archiveStatus'], {'inferred': 1, 'not_found': 1})

    def test_broken_archive_never_falls_back(self):
        with assets.Assets({k: [dict(path=k, size=1, modifiedNs=0)] for k in 'ab'}, {}) as source:
            for k in 'ab':
                source.add(k, {'x.nif': 0})
            with patch.object(source, '_member', side_effect=ValueError('bad member')):
                with self.assertRaises(ValueError):
                    source.archive_lookup('x.nif')
            self.assertEqual(source.queries['x.nif']['status'], 'unreadable')

    def test_compression_size_and_range(self):
        payload = b'abcabcabc'
        old = pack('<I', len(payload)) + zlib.compress(payload)
        self.assertEqual(members.decode(old, 104, 20), payload)
        raw = b'\x32abc\x03\x00'
        frame = pack('<I', 9) + bytes.fromhex('04224d18604000') + pack('<I', len(raw)) + raw + bytes(4)
        self.assertEqual(members.decode(frame, 105, 20), payload)
        for data, version, maximum in [(old, 104, 8), (old + b'!', 104, 12),
                                       (frame[:-1], 105, 12), (frame[:-6] + bytes(6), 105, 12)]:
            with self.assertRaises(ValueError):
                members.decode(data, version, maximum)

    def test_model_hints_do_not_resolve_a_literal_armor_link(self):
        from types import SimpleNamespace as Obj
        addon, armor = ('a.esp', 1), ('a.esp', 2)
        paths = ('meshes/b_1.nif', 'meshes/mask', 'meshes/none')
        def entry(kind, links):
            return Obj(kind=kind, links=links, models=[], attachments=set(), deleted=False)
        mod = Obj(name='A.esp', entries={addon: entry('ARMA', paths), armor: entry('ARMO', [addon])})
        rules.content({'a.esp': mod}, {'meshes/b_0.nif', 'meshes/mask.nif'}, self.emit)
        row, = self.rows
        self.assertEqual((row['code'], row['count'], row['paths']), ('missing_model', 3, list(paths)))
        self.assertEqual(row['oppositeWeight'], {paths[0]: 'meshes/b_0.nif'})
        self.assertEqual(row['withNifExtension'], {paths[1]: 'meshes/mask.nif'})

    def test_layer_versions_are_optional_labels_without_mutating_bridge(self):
        src = dict(kind='mod', name='a', overriddenBy={'b': 2, 'c': 1})
        row = generation.layer_versions(src, {'a': {'version': '1.5'}, 'b': {'version': '2'}})
        self.assertEqual(row['packageVersion'], '1.5')
        self.assertEqual(row['overriddenByVersions'], {'b': '2', 'c': None})
        self.assertNotIn('packageVersion', src)

    def test_nif_reads_blocks_and_bounds(self):
        data = nif(textures(b'Textures\\abc.dds', b''))
        self.assertEqual(meshes.texture_sets(data), (((0, 0, 'textures/abc.dds'),), ()))
        for bad in (data[:-1], data[:50]):
            with self.assertRaises(ValueError):
                meshes.texture_sets(bad)
        self.assertEqual(meshes.texture_sets(nif(textures(b'abc.txt'))), ((), ()))

    def test_nif_rejects_one_unsafe_slot_without_skipping_valid_siblings(self):
        for unsafe in (b'../outside.dds', b'Z:\\test.dds', b'\\\\host\\share.dds', b'/etc/a.dds', b'a\0x.dds'):
            data = nif(textures(unsafe, b'abc.dds'))
            slots, issues = meshes.texture_sets(data)
            self.assertEqual(slots, ((0, 1, 'textures/abc.dds'),))
            self.assertEqual([(v['block'], v['slot']) for v in issues], [(0, 0)])
        mesh = 'meshes/a.nif'
        with assets.Assets({mesh: [dict(name='src')]}, {}) as store:
            with patch.object(store, 'extract', return_value=(slots, issues)):
                counts = meshes.inspect(store, {}, self.emit, {mesh: 'ref'})
        self.assertEqual((counts['partial'], counts['slots']), (1, 1))
        self.assertEqual(self.rows[0]['code'], 'invalid_texture_slot')
        self.assertEqual(self.rows[1]['paths'], ['textures/abc.dds'])

    def test_nif_bad_layout_does_not_cross_block_or_guess_offsets(self):
        for bad in (b'', pack('<I', 0xffffffff), textures(b'a.dds') + b'x',
                    textures(b'bad.dds', b'foo.dds')[:-1]):
            slots, issues = meshes.texture_sets(nif(bad, textures(b'ok.dds')))
            self.assertEqual(slots, ((1, 0, 'textures/ok.dds'),))
            self.assertEqual([(v['block'], v['slot'], v['size']) for v in issues], [(0, None, len(bad))])

    def test_invalid_block_table_keeps_first_layout_error_without_using_earlier_slots(self):
        broken = nif(textures(b'first.dds'), pack('<I', 654321), textures(b'last.dds'))[:-2]
        with self.assertRaisesRegex(ValueError, 'range at block 2.*texture block 1.*654321'):
            meshes.texture_sets(broken)

    def test_direct_alias_and_fragment_are_separate(self):
        obj = pack('<HhI', 0, -1, 0x01000203)
        direct = attach(b'X', b'Link', 1, obj)
        frag = b'\x02' + pack('<H', 1) + small(b'') + bytes(9) + small(b'QF_Test') + small(b'F')
        alias = pack('<HHhI', 1, 0, 17, 0x800) + attach(b'Alias')
        rows, reason = vmad.parse(direct + frag + alias, b'QUST', lambda v: ('a', v))
        self.assertIsNone(reason)
        self.assertEqual([r.scope for r in rows], ['direct', 'fragment', 'alias:17'])
        self.assertEqual(rows[0].properties[0].values, ((('a', 0x01000203), -1),))
        rows, reason = vmad.parse(direct + b'\x01', b'QUST', lambda v: ('a', v))
        self.assertTrue(reason)
        self.assertEqual([r.name for r in rows], ['x'])

    def test_object_array_resolves_each_value_and_invalid_index(self):
        def resolve(n):
            if n > 0xffffff:
                raise ValueError('no master')
            return 'a', n
        values = pack('<I', 3) + b''.join(pack('<HhI', 0, -1, i) for i in (0x901, 0xff000902, 0))
        rows, _ = vmad.parse(attach(b'X', b'Ids', 11, values), b'INFO', resolve)
        self.assertEqual(rows[0].properties[0].values, ((('a', 0x901), -1), (('', 0xff000902), -1), (None, -1)))
        with self.assertRaises(ValueError):
            vmad.parse(attach(b'X', b'Bad', 11, values[:-1]), b'INFO', resolve)

    def test_engine_reference_is_not_missing_and_deletion_is_respected(self):
        plugin = records.Plugin('Skyrim.esm', 1.7, (), False, own={123: b'NPC_'})
        patcher = records.Plugin('patch.esp', 1.7, (), False, overrides={('skyrim.esm', 123): None})
        forms = links.Forms({'skyrim.esm': plugin, 'patch.esp': patcher})
        self.assertEqual(forms.status(('skyrim.esm', 0x14)), 'engine')
        self.assertEqual(forms.status(('patch.esp', 0x14)), 'missing')
        self.assertEqual(forms.status(('skyrim.esm', 123)), 'deleted')
        self.assertEqual(forms.status(('unknown.esm', 0x14)), 'unresolved')

    def test_no_master_player_reference_is_an_ambiguity_only_under_exact_conditions(self):
        for name, alias, masters, raw, owned, expected in (
                ('playerref', -1, (), 0x14, None, 'review'),
                ('playerref', -1, (), 0x14, b'REFR', None),
                ('playerref', -1, (), 0x14, False, 'risk'),
                ('playerref', -1, ('base.esm',), 0x14, None, 'risk'),
                ('playerref', -1, (), 0x15, None, 'risk'),
                ('another', -1, (), 0x14, None, 'risk'),
                ('playerref', 3, (), 0x14, None, 'risk')):
            self.rows.clear()
            p = records.Plugin('X.esp', 1, masters, False)
            if owned is not None:
                p.own[raw] = owned
            row = records.Entry('QUST', False)
            prop = vmad.Property(name, 1, ((('x.esp', raw), alias),))
            row.bindings = (vmad.Binding('direct', 'child', (prop,)),)
            p.entries['x.esp', 2] = row
            with assets.Assets({}, {}) as src:
                links.audit({'x.esp': p}, links.Forms({'x.esp': p}), src, self.emit)
            self.assertEqual([i['level'] for i in self.rows], [expected] if expected else [])
            if expected == 'review':
                self.assertEqual(self.rows[0]['code'], 'ambiguous_player_reference')

    def test_unavailable_vmad_ancestor_does_not_create_unknown_property(self):
        p = records.Plugin('x', 1, (), False)
        row = records.Entry('QUST', False)
        row.bindings = (vmad.Binding('direct', 'child', (vmad.Property('a', 3, (bytes(4),)),)),)
        p.entries['x', 2] = row
        with assets.Assets({'scripts/child.pex': []}, {}) as src:
            info = declarations.Interface('child', 'missing', {}, frozenset(), frozenset(), '3.2', frozenset())
            with patch.object(src, 'extract', side_effect=lambda key, *_: info if key.endswith('child.pex') else None):
                links.audit({'x': p}, links.Forms({'x': p}), src, self.emit)
        self.assertEqual([i['code'] for i in self.rows], ['missing_pex_ancestor'])

    def test_inactive_oar_parent_and_disabled_variants_are_ignored(self):
        disabled = dict(disabled=True, Conditions=[dict(requiredPlugin='A', condition='Hidden')])
        enabled = dict(requiredPlugin='A', condition='Test')
        path = 'meshes/a/config.json'
        doc = dict(conditions=[disabled, enabled], replacementAnimDatas=[
            dict(path='Data\\Meshes\\Anim', variants=[dict(filename='x.hkx'),
                 dict(filename='a.hkx', disabled=True), dict(filename='x.hkx')])])
        def issue(code, name, key, **data):
            self.emit('review', code, name, path=key, **data)
        with assets.Assets({path: [dict(name='example')]}, {}) as index:
            configuration._oar(doc, path, index, set(), 4, issue, Counter())
        self.assertEqual([i['code'] for i in self.rows],
                         ['oar_extension_unresolved', 'oar_variant_missing', 'oar_variant_missing'])
        self.assertEqual(self.rows[0]['condition'], 'Test')
        self.assertEqual(self.rows[1]['target'], 'meshes/anim/x.hkx')

    def test_fomod_only_follows_required_paths(self):
        buf = BytesIO()
        with ZipFile(buf, 'w') as archive:
            archive.writestr('x/fomod/ModuleConfig.xml', b'<config><requiredInstallFiles>'
                             b'<folder source="core" destination=""/>'
                             b'<file source="sub/file.esp" destination="renamed.esp"/>'
                             b'</requiredInstallFiles><optionalFileGroups/></config>')
            archive.writestr('x/core/Scripts/A.pex', b'a')
            archive.writestr('x/sub/file.esp', b'b')
            archive.writestr('x/opt/Scripts/other.pex', b'c')
        with ZipFile(buf) as archive:
            self.assertEqual(packages._required(archive), {'scripts/a.pex': 'x/core/scripts/a.pex',
                                                          'renamed.esp': 'x/sub/file.esp'})

    def test_7z_requires_one_verified_archive_even_after_bridge_interface_change(self):
        name = 'example.7z'
        digest = 'a' * 64

        class Current:
            def checksums(self, paths, *, limit):
                yield paths[0], digest, 42, None

            def read_input(self, path, *, limit):
                raise AssertionError('must use streaming API when present')

        class Previous:
            def read_input(self, path, *, limit, crc_only):
                return digest if crc_only else None, 42, None

        self.assertEqual(packages._pin_listing(Current(), name), digest)
        self.assertEqual(packages._pin_listing(Previous(), name), digest)
        for rows in ([], [(name, None, None, None)], [('other.7z', digest, 42, None)],
                     [(name, digest, 0, 'failed')], [(name, digest, 42, None)] * 2):
            with patch.object(Current, 'checksums', return_value=rows):
                with self.assertRaises(ValueError):
                    packages._pin_listing(Current(), name)

    def test_library_listings_require_a_basename_and_digest(self):
        pair = ('a' * 64, 'Path = sample.esp')
        self.assertEqual(packages.checked_listings(None), {})
        for bad in ('7z.exe', ['A.7z'], {'X.zip': pair}, {'../X.7z': pair}, {'C:\\X.7z': pair},
                    {'X.7z': ('wrong', 'Path = A.esp')}, {'X.7z': (pair[0], '')},
                    {'X.7z': pair, 'x.7Z': pair}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                packages.checked_listings(bad)

    def test_precomputed_listing_cannot_match_a_different_installer(self):
        listing = 'Path = opt/A.esp\nSize = 3\nCRC = 352441C2'
        selections = packages.checked_listings({'A.7z': ('a' * 64, listing)})
        for matches in (True, False):
            index, assets, emit = Mock(), Mock(), Mock()
            index.saved = {'paths': {'downloads': 'packages'}}
            index.layers.return_value = [dict(kind='mod', name='sample', path='mods/sample')]
            index.read_input.return_value = None, None, b'[General]\ninstallationFile=A.7z\n'
            index.checksums.return_value = [
                (str(Path('packages') / 'A.7z'), ('a' if matches else 'b') * 64, 0, None)]
            assets.cache = {}
            assets.files = {'a.esp': [dict(size=3, name='sample')]}
            assets.extract.return_value = zlib.crc32(b'abc')
            packages.inspect(index, 'test', assets, emit, selections)
            emit.assert_called_once()
            if matches:
                self.assertEqual(emit.call_args.args, ('review', 'installer_member_evidence', 'sample'))
                self.assertEqual(emit.call_args.kwargs['matches']['a.esp'][0]['member'], 'opt/A.esp')
            else:
                self.assertEqual(emit.call_args.args, ('gap', 'installer_read_limit', 'sample'))
                assets.extract.assert_not_called()

    def test_7z_listing_requires_size_and_crc(self):
        rows = 'Path = a.esp\r\nSize = 9\r\nCRC = 1234ABCD\r\n\r\nPath = b\r\nSize = 0'
        self.assertEqual(list(packages._seven_entries(rows)), [('a.esp', 9, 0x1234abcd)])
        self.assertIsNone(interfaces._version(b'not a library'))
