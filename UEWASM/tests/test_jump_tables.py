"""Regression coverage for the x86 sparse switch used by the UE3 player update."""

import struct
import sys
from pathlib import Path
from types import SimpleNamespace
import unittest

import iced_x86 as x86

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from uewasm.recomp.lift import Program


class SparseSwitchTests(unittest.TestCase):
    def test_compare_after_byte_lookup_already_bounds_dword_table(self):
        base = 0x400000
        image = bytearray(128)
        code = bytes.fromhex('0fb68040004000 83f804 7725 ff248550004000')
        image[:len(code)] = code
        image[0x40:0x45] = bytes([0, 0, 1, 1, 1])
        targets = {base + offset for offset in (0x20, 0x26, 0x2c, 0x32, 0x38)}
        struct.pack_into('<5I', image, 0x50, *sorted(targets))
        program = Program.__new__(Program)
        program.base = base
        program.bits = 32
        program.img = image
        program.pe = SimpleNamespace(image_size=len(image))
        program.text = [SimpleNamespace(rva=0, vsize=0x40)]
        program.relocs32 = set()
        instructions = list(x86.Decoder(32, code, ip=base))
        self.assertEqual(program.jump_table(base, base + 0x40, instructions), targets)

    def test_byte_selector_uses_base_register(self):
        base = 0x400000
        image = bytearray(128)
        # CMP AL,2 belongs to an earlier condition. EDI bounds the byte selector.
        code = bytes.fromhex('b002 3c02 8b7c2404 83ff08 7725 0fb68740004000 ff248550004000')
        image[:len(code)] = code
        image[0x40:0x49] = bytes([0, 1, 3, 2, 0, 1, 3, 2, 2])
        targets = {base + offset for offset in (0x20, 0x26, 0x2c, 0x32)}
        struct.pack_into('<4I', image, 0x50, *sorted(targets))
        program = Program.__new__(Program)
        program.base = base
        program.bits = 32
        program.img = image
        program.pe = SimpleNamespace(image_size=len(image))
        program.text = [SimpleNamespace(rva=0, vsize=0x40)]
        program.relocs32 = set()
        instructions = list(x86.Decoder(32, code, ip=base))
        self.assertEqual(program.jump_table(base, base + 0x38, instructions), targets)


if __name__ == '__main__':
    unittest.main()
