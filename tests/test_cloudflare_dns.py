import contextlib
import importlib.machinery
import importlib.util
import io
import pathlib
import types
import unittest


SCRIPT = pathlib.Path(__file__).parents[1] / "dns" / "cloudflare-dns"
LOADER = importlib.machinery.SourceFileLoader("cloudflare_dns", str(SCRIPT))
SPEC = importlib.util.spec_from_loader(LOADER.name, LOADER)
cloudflare_dns = importlib.util.module_from_spec(SPEC)
LOADER.exec_module(cloudflare_dns)


class FakeClient:
    def __init__(self, records):
        self.records = records
        self.writes = []

    def request(self, method, path, query=None, body=None):
        if path == "/zones":
            return [{"id": "zone-id", "name": "example.com"}]
        if path == "/zones/zone-id/dns_records" and method == "GET":
            return self.records
        if method == "PATCH":
            self.writes.append((method, path, body))
            return {**self.records[0], **body}
        if method == "POST":
            self.writes.append((method, path, body))
            return {"id": "new-record", "proxied": False, **body}
        raise AssertionError(f"unexpected request: {method} {path}")


def args(ttl):
    return types.SimpleNamespace(
        zone="example.com",
        type="TXT",
        name="@",
        content="verification=value",
        ttl=ttl,
        priority=None,
        proxied=None,
        dry_run=False,
    )


def run_ensure(client, command_args):
    with contextlib.redirect_stdout(io.StringIO()):
        return cloudflare_dns.command_ensure(client, command_args)


class EnsureTtlTests(unittest.TestCase):
    def test_explicit_ttl_updates_matching_record(self):
        client = FakeClient([
            {
                "id": "record-id",
                "type": "TXT",
                "name": "example.com",
                "content": "verification=value",
                "ttl": 300,
                "proxied": False,
            }
        ])

        self.assertEqual(run_ensure(client, args(ttl=3600)), 0)
        self.assertEqual(
            client.writes,
            [
                (
                    "PATCH",
                    "/zones/zone-id/dns_records/record-id",
                    {"ttl": 3600},
                )
            ],
        )

    def test_omitted_ttl_preserves_matching_record(self):
        client = FakeClient([
            {
                "id": "record-id",
                "type": "TXT",
                "name": "example.com",
                "content": "verification=value",
                "ttl": 300,
                "proxied": False,
            }
        ])

        self.assertEqual(run_ensure(client, args(ttl=None)), 0)
        self.assertEqual(client.writes, [])

    def test_new_record_defaults_to_automatic_ttl(self):
        client = FakeClient([])

        self.assertEqual(run_ensure(client, args(ttl=None)), 0)
        self.assertEqual(client.writes[0][0], "POST")
        self.assertEqual(client.writes[0][2]["ttl"], 1)


if __name__ == "__main__":
    unittest.main()
