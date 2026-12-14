import unittest
from syslog_receiver import SourcePolicy, parse_syslog

class SyslogParserTests(unittest.TestCase):
    def test_rfc5424_parses_header_and_priority(self):
        event=parse_syslog("<34>1 2026-12-14T10:00:00Z router01 firewall 42 ID47 - blocked packet","192.0.2.10",5514)
        self.assertEqual(event["format"],"rfc5424")
        self.assertEqual(event["facility"],"auth")
        self.assertEqual(event["severity"],"critical")
        self.assertEqual(event["hostname"],"router01")
        self.assertEqual(event["message"],"blocked packet")
    def test_rfc3164_parses_header(self):
        event=parse_syslog("<13>Dec 14 10:00:00 host1 sshd[10]: accepted","127.0.0.1",514)
        self.assertEqual(event["format"],"rfc3164")
        self.assertEqual(event["facility"],"user")
        self.assertEqual(event["severity"],"notice")
        self.assertIn("sshd[10]",event["message"])
    def test_unknown_format_preserves_raw(self):
        event=parse_syslog("vendor-specific message","127.0.0.1",514)
        self.assertEqual(event["format"],"unknown")
        self.assertEqual(event["raw"],"vendor-specific message")
    def test_invalid_priority_is_not_mapped(self):
        event=parse_syslog("<999>invalid","127.0.0.1",514)
        self.assertIsNone(event["facility"])
        self.assertIsNone(event["severity"])

class SourcePolicyTests(unittest.TestCase):
    def test_cidr_allowlist(self):
        policy=SourcePolicy(["192.0.2.0/24","2001:db8::/32"])
        self.assertTrue(policy.permits("192.0.2.20"))
        self.assertTrue(policy.permits("2001:db8::1"))
        self.assertFalse(policy.permits("198.51.100.2"))
    def test_empty_allowlist_allows(self):
        self.assertTrue(SourcePolicy([]).permits("203.0.113.5"))

if __name__=="__main__": unittest.main()
