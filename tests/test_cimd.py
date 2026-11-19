"""cimd.py: the one fetch Belong's server makes to an address someone else names (TRUST.md #115). Every rule with a
stub resolver and a stub connection: no test reaches the network."""
from __future__ import annotations

import json
import unittest

from belong import cimd
from belong.cimd import FetchError, Fetcher, address_ok, url_parts

DOC = {"client_id": "https://agent.example/client.json", "client_name": "Agent",
       "redirect_uris": ["https://agent.example/cb"]}


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def fetcher(ips=("93.184.216.34",), status=200, ctype="application/json", body=None, cache="", clock=None,
            slow=0.0):
    seen = {"connects": []}
    clock = clock or Clock()

    def resolve(host):
        seen["resolved"] = host
        return list(ips)

    def connect(ip, host, path, timeout):
        seen["connects"].append((ip, host, path, timeout))
        clock.t += slow
        return status, ctype, cache, json.dumps(DOC).encode() if body is None else body

    return Fetcher(resolve=resolve, connect=connect, clock=clock), seen, clock


class Addresses(unittest.TestCase):
    def test_only_https_on_443_by_name(self):
        good = ("https://agent.example/client.json", "https://agent.example:443/c.json", "https://a.b.example/x?y=1")
        for url in good:
            self.assertIsNotNone(url_parts(url), url)
        for url in ("http://agent.example/c.json", "https://agent.example:8443/c.json", "https://u@agent.example/c",
                    "https://u:p@agent.example/c", "https://agent.example/c#f", "https://10.0.0.1/c",
                    "https://[::1]/c", "https://localhost/c", "https://agent.example/" + "x" * 600,
                    "https://agent.example/a b", "https://agént.example/c", "ftp://agent.example/c", "", None,
                    "https://agent.example\\@evil.example/", "https:///c"):
            self.assertIsNone(url_parts(url), url)

    def test_only_public_addresses_embedded_ipv4_included(self):
        for ip in ("93.184.216.34", "2606:2800:220:1:248:1893:25c8:1946"):
            self.assertTrue(address_ok(ip), ip)
        for ip in ("10.0.0.1", "127.0.0.1", "169.254.169.254", "100.64.0.1", "192.168.1.1", "0.0.0.0", "::1",
                   "fe80::1", "fc00::1", "::ffff:10.0.0.1", "::ffff:127.0.0.1", "2002:0a00:0001::1",
                   "2001:0:4136:e378:8000:63bf:f5ff:fffe", "64:ff9b::a00:1", "224.0.0.1", "ff02::1", "fe80::1%en0",
                   "192.0.2.1", "not an ip"):
            self.assertFalse(address_ok(ip), ip)


class Fetching(unittest.TestCase):
    def test_a_good_document_is_fetched_from_the_checked_address(self):
        f, seen, _ = fetcher()
        self.assertEqual(f(DOC["client_id"]), DOC)
        ip, host, path, timeout = seen["connects"][0]
        self.assertEqual((ip, host, path), ("93.184.216.34", "agent.example", "/client.json"))
        self.assertLessEqual(timeout, cimd.TIMEOUT)

    def test_a_name_pointing_inside_is_never_fetched(self):
        for ips in (("10.0.0.1",), ("93.184.216.34", "127.0.0.1"), ("::ffff:10.0.0.1",), ()):
            f, seen, _ = fetcher(ips=ips)
            with self.assertRaises(FetchError, msg=ips):
                f(DOC["client_id"])
            self.assertEqual(seen["connects"], [], ips)

    def test_only_a_quick_small_json_200(self):
        for kw in ({"status": 302}, {"status": 404}, {"ctype": "text/html"}, {"body": b"x" * (cimd.BODY_MAX + 1)},
                   {"body": b"[1, 2]"}, {"body": b"not json"}, {"slow": cimd.TIMEOUT + 1}):
            f, _, _ = fetcher(**kw)
            with self.assertRaises(FetchError, msg=kw):
                f(DOC["client_id"])
        f, _, _ = fetcher(ctype="application/json; charset=utf-8")
        self.assertEqual(f(DOC["client_id"]), DOC)

    def test_kept_in_memory_for_its_max_age_within_bounds(self):
        f, seen, clock = fetcher(cache="public, max-age=60")
        f(DOC["client_id"])
        clock.t += cimd.CACHE_MIN - 1
        f(DOC["client_id"])
        self.assertEqual(len(seen["connects"]), 1)  # at least five minutes, even when it asks for one
        clock.t += 2
        f(DOC["client_id"])
        self.assertEqual(len(seen["connects"]), 2)
        f, seen, clock = fetcher(cache="max-age=999999999")
        f(DOC["client_id"])
        clock.t += cimd.CACHE_MAX + 1
        f(DOC["client_id"])
        self.assertEqual(len(seen["connects"]), 2)  # never more than a day

    def test_rate_limited_server_wide_and_per_browser(self):
        f, _, _ = fetcher()
        for n in range(cimd.PER_PEER_PER_MINUTE):
            f(f"https://agent.example/c{n}.json", "198.51.100.7")
        with self.assertRaises(FetchError):
            f("https://agent.example/other.json", "198.51.100.7")
        f("https://agent.example/other.json", "198.51.100.8")
        f, _, _ = fetcher()
        for n in range(cimd.PER_MINUTE):
            f(f"https://agent.example/c{n}.json", f"198.51.100.{n}")
        with self.assertRaises(FetchError):
            f("https://agent.example/last.json", "203.0.113.1")


if __name__ == "__main__":
    unittest.main()
