import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


PARSER = Path(__file__).resolve().parents[1] / "ruantiblock/files/usr/libexec/ruantiblock/ruab_parser_user_entries"
SHELL = shutil.which("sh")


class SourceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.env = dict(
            os.environ,
            RUAB_ROOT=".", CONFIG_DIR=".", DATA_DIR=".", ENTRIES_REMOTE="",
            WGET_CMD="./wget", WGET_PARAMS="-q -O", ENABLE_LOGGING="0",
            USER_ENTRIES_REMOTE_DOWNLOAD_ATTEMPTS="2", USER_ENTRIES_REMOTE_DOWNLOAD_TIMEOUT="0",
            DNSMASQ_DATA_FILE_TMP="native.dns",
            IP_DATA_FILE_USER_INSTANCES_TMP="user.nft",
            DNSMASQ_DATA_FILE_USER_INSTANCES_TMP="user.dns",
            USER_ENTRIES_STATUS_FILE_TMP="status",
            BYPASS_MODE="1", BYPASS_ENTRIES_DNS="1.1.1.1",
            IP_DATA_FILE_BYPASS_TMP="bypass.nft", DNSMASQ_DATA_FILE_BYPASS_TMP="bypass.dns",
        )
        self.put("native.dns", "nftset=/native.example/4#ip#r#d\n")
        self.put("user_entries", "")
        self.put("wget", """#!/bin/sh
[ "$1" = -q ] && [ "$2" = -O ] || exit 2
id=${4##*/}
if [ -f "$id.retry" ]; then
    rm "$id.retry"
    printf 'partial.example\\n' > "$3"
    exit 1
fi
cat "source.$id" > "$3"
""")
        (self.root / "wget").chmod(0o755)

    def put(self, name, text):
        (self.root / name).write_bytes(text.encode())

    def get(self, name):
        return (self.root / name).read_text()

    def parse(self, mode="user", check=True):
        return subprocess.run([SHELL, PARSER.as_posix(), mode], cwd=self.root, env=self.env,
                              text=True, capture_output=True, check=check, timeout=15)

    def test_eight_sources_merge_in_order_and_report_their_own_unique_counts(self):
        urls = [f"https://lists.example/{i}" for i in range(8)]
        self.env["ENTRIES_REMOTE"] = " ".join(urls)
        self.put("user_entries", "native.example\nShared.example 9.9.9.9#5353\r\n203.0.113.0/24\n")
        for i in range(8):
            self.put(f"source.{i}", f"shared.example\n203.0.113.0/24\n192.0.2.1\nlist{i}.example\nlist{i}.example\n")
        self.put("3.retry", "")
        self.parse()
        self.assertEqual(self.get("status").splitlines(), ["1 0 2 local"] + [f"1 1 2 {url}" for url in urls])
        self.assertEqual(self.get("user.dns").splitlines(), [
            "server=/shared.example/9.9.9.9#5353", "nftset=/shared.example/4#ip#r#d",
            *(f"nftset=/list{i}.example/4#ip#r#d" for i in range(8)),
        ])
        nft = self.get("user.nft")
        self.assertIn("set uc ", nft)
        self.assertIn("set ui ", nft)
        self.assertEqual(nft.count("203.0.113.0/24"), 1)
        self.assertEqual(nft.count("192.0.2.1"), 1)

    def test_bad_sources_do_not_replace_output_or_execute_url_text(self):
        urls = ["https://lists.example/ok", "https://lists.example/empty", "https://lists.example/$(touch${IFS}unsafe)"]
        self.env["ENTRIES_REMOTE"] = " ".join(urls)
        self.put("source.ok", "valid.example\n")
        self.put("source.empty", "# no usable records\n999.0.0.1\n192.0.2.0/33\n<html>error</html>\n")
        for name in ("user.nft", "user.dns", "status"):
            self.put(name, "working")
        result = self.parse(check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(urls[1], result.stderr)
        self.assertIn(urls[2], result.stderr)
        self.assertFalse((self.root / "unsafe").exists())
        for name in ("user.nft", "user.dns", "status"):
            self.assertEqual(self.get(name), "working")

    def test_empty_download_fails_even_with_valid_local_entries(self):
        self.put("user_entries", "working.example\n")
        self.put("source.empty", "")
        self.env["ENTRIES_REMOTE"] = "https://lists.example/empty"
        result = self.parse(check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("https://lists.example/empty", result.stderr)
        self.assertIn("attempt 2", result.stderr)

    def test_disabled_bypass_clears_old_entries_without_consuming_user_urls(self):
        self.env.update(BYPASS_MODE="0", ENTRIES_REMOTE="https://lists.example/missing")
        self.put("bypass_entries", "old.example\n192.0.2.1\n")
        self.put("bypass.dns", "nftset=/old.example/4#ip#r#bd\n")
        self.parse("bypass")
        self.assertEqual(self.get("bypass.dns"), "")
        self.assertNotIn("192.0.2.1", self.get("bypass.nft"))

    def test_bad_bypass_dns_is_reported_only_when_enabled(self):
        self.env["BYPASS_ENTRIES_DNS"] = "1.1.1.1#70000"
        self.put("bypass_entries", "direct.example\n")
        result = self.parse("bypass", check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("invalid bypass DNS", result.stderr)
        self.env["BYPASS_MODE"] = "0"
        self.parse("bypass")
        self.assertEqual(self.get("bypass.dns"), "")

    def test_bypass_uses_separate_sets_and_per_line_dns_wins(self):
        self.put("bypass_entries", "native.example\nother.example 9.9.9.9#53\n192.0.2.0/24\n203.0.113.1\n")
        self.parse("bypass")
        self.assertEqual(self.get("bypass.dns").splitlines(), [
            "server=/native.example/1.1.1.1", "nftset=/native.example/4#ip#r#bd",
            "server=/other.example/9.9.9.9#53", "nftset=/other.example/4#ip#r#bd",
        ])
        nft = self.get("bypass.nft")
        self.assertIn("set bi ", nft)
        self.assertIn("192.0.2.0/24", nft)
        self.assertIn("203.0.113.1", nft)
