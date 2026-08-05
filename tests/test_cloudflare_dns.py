import contextlib
import importlib.machinery
import importlib.util
import io
import os
import pathlib
import types
import unittest
from unittest import mock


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


def args(ttl=None, record_type="TXT", priority=None, proxied=None):
    return types.SimpleNamespace(
        zone="example.com",
        type=record_type,
        name="@",
        content="verification=value",
        ttl=ttl,
        priority=priority,
        proxied=proxied,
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
                    {
                        "type": "TXT",
                        "name": "example.com",
                        "content": "verification=value",
                        "ttl": 3600,
                        "proxied": False,
                    },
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


class EnsureBranchTests(unittest.TestCase):
    def test_mx_and_uri_require_priority(self):
        for record_type in ("MX", "URI"):
            with self.subTest(record_type=record_type):
                client = FakeClient([])

                with self.assertRaisesRegex(
                    cloudflare_dns.CloudflareError,
                    "MX and URI records require --priority",
                ):
                    run_ensure(client, args(record_type=record_type))
                self.assertEqual(client.writes, [])

    def test_proxied_updates_matching_record(self):
        client = FakeClient([
            {
                "id": "record-id",
                "type": "CNAME",
                "name": "example.com",
                "content": "verification=value",
                "ttl": 1,
                "proxied": True,
            }
        ])

        self.assertEqual(
            run_ensure(
                client,
                args(record_type="CNAME", proxied=False),
            ),
            0,
        )
        self.assertEqual(
            client.writes,
            [
                (
                    "PATCH",
                    "/zones/zone-id/dns_records/record-id",
                    {
                        "type": "CNAME",
                        "name": "example.com",
                        "content": "verification=value",
                        "ttl": 1,
                        "proxied": False,
                    },
                )
            ],
        )

    def test_proxied_rejects_unsupported_record_type(self):
        client = FakeClient([])

        with self.assertRaisesRegex(
            cloudflare_dns.CloudflareError,
            "--proxied is supported only",
        ):
            run_ensure(client, args(record_type="TXT", proxied=False))
        self.assertEqual(client.writes, [])

    def test_multiple_same_content_records_refuse_ambiguous_update(self):
        record = {
            "type": "TXT",
            "name": "example.com",
            "content": "verification=value",
            "ttl": 300,
            "proxied": False,
        }
        client = FakeClient([
            {"id": "record-one", **record},
            {"id": "record-two", **record},
        ])

        with self.assertRaisesRegex(
            cloudflare_dns.CloudflareError,
            "Multiple TXT records",
        ):
            run_ensure(client, args(ttl=3600))
        self.assertEqual(client.writes, [])


class MatchingRecordsTests(unittest.TestCase):
    def test_matching_records_fetches_every_page(self):
        first_page = [
            {
                "id": f"record-{index}",
                "type": "TXT",
                "name": "example.com",
                "content": f"other={index}",
            }
            for index in range(100)
        ]
        final_record = {
            "id": "record-final",
            "type": "TXT",
            "name": "example.com",
            "content": "verification=value",
        }

        class PaginatedClient:
            def __init__(self):
                self.pages = []

            def request(self, method, path, query=None, body=None):
                self.pages.append(query["page"])
                return first_page if query["page"] == 1 else [final_record]

        client = PaginatedClient()
        records = cloudflare_dns.matching_records(
            client, "zone-id", "TXT", "example.com"
        )

        self.assertEqual(len(records), 101)
        self.assertEqual(records[-1], final_record)
        self.assertEqual(client.pages, [1, 2])


class AuthHeaderTests(unittest.TestCase):
    @mock.patch.dict(os.environ, {}, clear=True)
    def test_missing_credentials_message_lists_every_alias(self):
        with self.assertRaises(cloudflare_dns.CloudflareError) as caught:
            cloudflare_dns.auth_headers()

        message = str(caught.exception)
        for name in (
            "CLOUDFLARE_API_TOKEN",
            "CF_API_TOKEN",
            "CLOUDFLARE_API_KEY",
            "CF_API_KEY",
            "CLOUDFLARE_EMAIL",
            "CF_API_EMAIL",
        ):
            self.assertIn(name, message)


if __name__ == "__main__":
    unittest.main()
