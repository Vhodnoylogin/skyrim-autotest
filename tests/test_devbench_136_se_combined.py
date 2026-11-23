import unittest
from pathlib import Path
from unittest.mock import patch

from tools import apply_devbench_136_se_combined as recipe


TOOLS = b'#include "Tools.h"\n\n{\n\t\tRegisterInputTool(a_registry, a_events);\n}\n'
MAIN = (b'#include "GameEvents.h"\n#include "KeyboardInput.h"\n\n'
        b'\tvoid OnMessage(SKSE::MessagingInterface::Message* a_msg)\n\t{\n'
        b'\t\tif (!a_msg)\n\t\t\treturn;\n\t\tdvb::OnSKSEMessage(a_msg->type);\n'
        b'\t\tif (a_msg->type == SKSE::MessagingInterface::kPostLoadGame)\n'
        b'\t\t\tdvb::FreeCamera::EndLoad();\n\t}\n\n'
        b'SKSEPluginLoad(const SKSE::LoadInterface* a_skse)\n{\n\tSKSE::Init(a_skse);\n\tInitLogging();\n}\n')


class CombinedTests(unittest.TestCase):
    def test_se_collection_registration_is_unique_and_keeps_original_hooks(self):
        tools, main = recipe._combined_core(TOOLS, MAIN)
        self.assertEqual(tools.count(b'RegisterInputTool(a_registry, a_events);'), 1)
        for name in (b'InventoryMenuReadback', b'NPCPersistence', b'EngineHitWitness'):
            self.assertEqual(tools.count(b'#include "' + name + b'.h"'), 1)
            self.assertEqual(tools.count(name + b'::Register(a_registry);'), 1)
        self.assertIn(b'InventoryMenuReadback::Register(a_registry);\n'
                      b'\t\tif (!REL::Module::IsVR()) {\n'
                      b'\t\t\tEngineHitWitness::Register(a_registry);\n'
                      b'\t\t\tNPCPersistence::Register(a_registry);\n', tools)
        self.assertEqual(main.count(b'dvb::NPCPersistence::Initialize();'), 1)
        self.assertIn(b'SKSE::Init(a_skse);\n\tif (!REL::Module::IsVR())\n'
                      b'\t\tdvb::NPCPersistence::Initialize();\n\tInitLogging();', main)
        self.assertEqual(main.count(b'dvb::OnSKSEMessage(a_msg->type);'), 1)
        self.assertEqual(main.count(b'dvb::NPCPersistence::OnSKSEMessage(a_msg);'), 1)
        self.assertEqual(main.count(b'dvb::EngineHitWitness::OnMessage(a_msg);'), 1)
        self.assertEqual(main.count(b'#include "SEGameplayLook.h"'), 1)
        self.assertEqual(main.count(b'dvb::SEGameplayLook::Lifecycle(a_msg->type);'), 1)
        self.assertIn(b'return;\n\t\tif (!REL::Module::IsVR()) {\n'
                      b'\t\t\tdvb::EngineHitWitness::OnMessage(a_msg);\n'
                      b'\t\t\tdvb::NPCPersistence::OnSKSEMessage(a_msg);', main)

    def test_editor_bytes_and_repeated_seams_are_checked(self):
        def dos(data):
            return data.replace(b'\n', b'\r\n')

        self.assertEqual(recipe._combined_core(dos(TOOLS), dos(MAIN)),
                         tuple(dos(data) for data in recipe._combined_core(TOOLS, MAIN)))
        with self.assertRaisesRegex(ValueError, 'unavailable or ambiguous'):
            recipe._combined_core(TOOLS * 2, MAIN)
        with self.assertRaisesRegex(ValueError, 'Mixed or bare-CR'):
            recipe._combined_core(dos(TOOLS) + b'\n', MAIN)

    def test_subject_sources_refuse_the_composition(self):
        with patch.object(recipe, '_changed', return_value={'src/SubjectProvider.cpp'}), \
                self.assertRaisesRegex(ValueError, 'Unexpected local DevBench source'):
            recipe._decoder_inputs(Path('unused'), recipe.hit.DEV_BENCH)
        with patch.object(recipe, '_changed', return_value=set()), \
                patch.object(recipe, '_git', return_value=b'src/IgnoredModule.cpp\0'), \
                self.assertRaisesRegex(ValueError, 'Unexpected local DevBench source'):
            recipe._decoder_inputs(Path('unused'), recipe.hit.DEV_BENCH)

    def test_decoder_checkout_must_have_only_exact_commonlib_repair(self):
        with patch.object(recipe, '_changed', side_effect=[set(), {'src/unrelated.cpp'}]), \
                patch.object(recipe, '_git', return_value=b''), \
                self.assertRaisesRegex(ValueError, 'Unexpected CommonLib changes'):
            recipe._decoder_inputs(Path('unused'), recipe.hit.DEV_BENCH)
