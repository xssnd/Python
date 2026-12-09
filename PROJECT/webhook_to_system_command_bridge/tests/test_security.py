import json
import os
import tempfile
import unittest
from pathlib import Path

from webhook_bridge import ReplayStore, load_config

class BridgeSecurityTests(unittest.TestCase):
    def test_config_rejects_group_or_world_writable_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            path.write_text(json.dumps({"keys":{"ci":"SECRET"},"actions":{"run":{"argv":["/bin/true"]}}}))
            path.chmod(0o666)
            with self.assertRaisesRegex(ValueError, "writable"):
                load_config(path)

    def test_config_rejects_invalid_client_network(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            path.write_text(json.dumps({"keys":{"ci":"SECRET"},"actions":{"run":{"argv":["/bin/true"]}},"allowed_clients":["not-an-ip"]}))
            path.chmod(0o600)
            with self.assertRaises(ValueError):
                load_config(path)

    def test_config_rejects_non_integer_timeout(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            path.write_text(json.dumps({"keys":{"ci":"SECRET"},"actions":{"run":{"argv":["/bin/true"],"timeout":"10"}}}))
            path.chmod(0o600)
            with self.assertRaisesRegex(ValueError, "timeout"):
                load_config(path)

    def test_request_id_is_idempotent_and_conflict_detected(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = ReplayStore(str(Path(tmp) / "state.sqlite"))
            self.assertEqual(store.claim("nonce_abcdefghijklmnop", 100, "build-1", "fingerprint"), "ok")
            self.assertEqual(store.claim("nonce_abcdefghijklmnop2", 101, "build-1", "fingerprint"), "duplicate")
            self.assertEqual(store.claim("nonce_abcdefghijklmnop3", 102, "build-1", "different"), "conflict")
            self.assertEqual(store.claim("nonce_abcdefghijklmnop", 100, "", "fingerprint"), "replay")

if __name__ == "__main__":
    unittest.main()
