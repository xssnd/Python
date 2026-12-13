import unittest
from power_controller import build_magic_packet, normalize_mac

class WoLTests(unittest.TestCase):
    def test_magic_packet(self):
        packet = build_magic_packet("00:11:22:33:44:55")
        self.assertEqual(len(packet), 102)
        self.assertEqual(packet[:6], bytes([255]) * 6)
        self.assertEqual(packet[6:], bytes.fromhex("001122334455") * 16)

    def test_normalize(self):
        self.assertEqual(normalize_mac("00-11-22-33-44-55"), "00:11:22:33:44:55")

    def test_invalid_mac(self):
        with self.assertRaises(ValueError):
            build_magic_packet("invalid")

if __name__ == "__main__":
    unittest.main()
