from pathlib import Path
import struct
import subprocess
import tempfile
import unittest

TOOL = Path('build/xm2btn').resolve()


def module(note=49, channels=10, order=0, packed=True):
    header = (b'Extended Module: ' + b'buttons'.ljust(20) + b'\x1a'
              + b'FastTracker v2.00'.ljust(20)
              + struct.pack('<HI8H', 0x104, 276, 1, 0, channels, 1, 0, 1, 6, 125)
              + bytes([order]) + bytes(255))
    data = bytearray()
    for row in range(64):
        for channel in range(channels):
            hit = row in (0, 8, 16, 32, 48, 56) and channel in (5, 6, 7)
            if packed:
                data.extend([0x81, note] if hit else [0x80])
            else:
                data.extend([note if hit else 0, 0, 0, 0, 0])
    return header + struct.pack('<IBHH', 9, 0, 64, len(data)) + data


class ConverterTest(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)

    def convert(self, data, *options):
        (self.root / 'music.xm').write_bytes(data)
        return subprocess.run([TOOL, *options, 'music.xm'], cwd=self.root,
                              capture_output=True, text=True, timeout=10)

    def test_invalid_input_leaves_output_alone(self):
        output = self.root / 'result.asm'
        output.write_text('keep')
        data = module()
        for invalid in (b'', data[:200], data[:-1], b'X' + data[1:],
                        module(order=1), module(channels=7)):
            with self.subTest(length=len(invalid)):
                result = self.convert(invalid, '--output=result.asm')
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn('xm2btn:', result.stderr)
                self.assertEqual(output.read_text(), 'keep')

    def test_input_cannot_be_its_own_output(self):
        data = module()
        result = self.convert(data, '--output=music.xm')
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual((self.root / 'music.xm').read_bytes(), data)

    def test_unpacked_notes_match_packed_output(self):
        packed = self.convert(module())
        unpacked = self.convert(module(packed=False), '--output=chart.asm')
        self.assertEqual(packed.returncode, 0, packed.stderr)
        self.assertEqual(unpacked.returncode, 0, unpacked.stderr)
        self.assertEqual(packed.stdout, (self.root / 'chart.asm').read_text())
        self.assertEqual(unpacked.stdout, '')

    def test_lanes_delays_and_single_start_marker_for_each_difficulty(self):
        for note, lane in ((49, 1), (51, 2)):
            result = self.convert(module(note, channels=8))
            self.assertEqual(result.returncode, 0, result.stderr)
            lines = []
            for level in ('easy', 'normal', 'hard'):
                label = 'music_' + level
                data = ['$%d%d' % (lane, delay) for delay in (3, 3, 5, 5, 3, 0)]
                lines.extend([label + ':', '.db $07,$00', '.dw ' + label + '_data',
                              '.dw $0000 : .db $00,$00', label + '_data:',
                              '.db ' + ','.join(data) + ',$F0'])
            self.assertEqual(result.stdout.splitlines()[1:], lines)

    def test_marker_table_limit(self):
        # One pattern with 64 marker pairs exceeds the 63 extra slots.
        cell = bytes([0x89, 49, 7])
        data = (bytes([0x80]) * 5 + cell + bytes([0x80]) * 2) * 128
        header = module(channels=8)[:336]
        result = self.convert(header + struct.pack('<IBHH', 9, 0, 128, len(data)) + data)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn('conversion failed', result.stderr)


if __name__ == '__main__':
    unittest.main()
