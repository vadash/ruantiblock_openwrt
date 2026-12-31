import json
import os
import shutil
import subprocess
import time
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
MAIN = ROOT / "ruantiblock/files/usr/bin/ruantiblock"
HELPER = ROOT / "ruantiblock/files/usr/libexec/ruantiblock/ruab_list_cache"
SHELL = shutil.which("sh")


class RuantiblockCacheTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        for directory in (
            "bin",
            "etc/config",
            "etc/init.d",
            "etc/ruantiblock",
            "usr/bin",
            "usr/libexec/ruantiblock",
            "usr/share/ruantiblock",
            "var/ruantiblock",
            "var/dnsmasq.d",
            "var/run",
            "tmp",
        ):
            (self.root / directory).mkdir(parents=True, exist_ok=True)
        self.copy_runtime()
        self.write_commands()
        self.write_config()
        real_mv = subprocess.run(
            [SHELL, "-c", "command -v mv"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
        self.environment = os.environ.copy()
        self.environment.update(
            RUAB_ROOT=self.shell_root,
            DATA_DIR=f"{self.shell_root}/var/ruantiblock",
            DNSMASQ_CONFDIR=f"{self.shell_root}/var/dnsmasq.d",
            REAL_MV=real_mv,
            PATH=(self.root / "bin").as_posix() + os.pathsep + self.environment["PATH"],
        )
        self.write_runtime("old")
        self.new_main = self.write_network("203.0.113.1")
        (self.root / "tmp/network.dnsmasq").write_text("nftset=/example.org/4#ip#r#d\n")
        (self.root / "tmp/network.status").write_text("1 1 1\n")

    def write_network(self, ip):
        payload = (
            "flush set ip r c\nflush set ip r i\ntable ip r {\n"
            "set c {type ipv4_addr;size 65535;policy performance;flags interval;auto-merge;elements={198.51.100.0/24,};}\n"
            "set i {type ipv4_addr;size 1000000;policy performance;flags dynamic;elements={" + ip + ",};}\n}\n"
        )
        (self.root / "tmp/network.ip").write_text(payload)
        return payload

    @property
    def main(self):
        return self.root / "usr/bin/ruantiblock"

    @property
    def helper(self):
        return self.root / "usr/libexec/ruantiblock/ruab_list_cache"

    @property
    def cache(self):
        return self.root / "etc/ruantiblock/cache/lists.tar.gz"

    @property
    def shell_root(self):
        path = self.root.as_posix()
        if os.name == "nt":
            return f"/{path[0].lower()}{path[2:]}"
        return path

    def copy_runtime(self):
        shutil.copy2(MAIN, self.main)
        shutil.copy2(HELPER, self.helper)
        for name in ("nft_functions", "info_output"):
            shutil.copy2(
                ROOT / "ruantiblock/files/usr/share/ruantiblock" / name,
                self.root / "usr/share/ruantiblock" / name,
            )
        (self.root / "usr/share/ruantiblock/blacklist_sources").write_text(
            'DL_IPSET_URL=https://example.invalid/network.ip\n'
            'DL_DMASK_URL=https://example.invalid/network.dnsmasq\n'
            'DL_STAT_URL=https://example.invalid/network.status\n', newline="\n"
        )
        parser = self.helper.with_name("ruab_parser_user_entries")
        shutil.copy2(HELPER.with_name(parser.name), parser)
        shutil.copy2(HELPER.with_name("ruab_download"), self.helper.parent)
        shutil.copy2(HELPER.with_name("ruab_ipv4.awk"), self.helper.parent)
        for path in (self.main, self.helper, parser):
            path.chmod(0o755)

    def write_commands(self):
        commands = {
            "nft": """#!/bin/sh
printf 'nft %s\\n' "$*" >> "$RUAB_ROOT/tmp/nft.log"
case "$1" in
    -t)
        [ -f "$RUAB_ROOT/tmp/nft_running" ]
        exit $?
    ;;
    -n)
        if [ "$*" = "-n list set ip r d" ] && [ -f "$RUAB_ROOT/tmp/dynamic" ]; then
            cat "$RUAB_ROOT/tmp/dynamic"
        fi
    ;;
    -f)
        cat "$2" > "$RUAB_ROOT/tmp/batch"
        cat "$RUAB_ROOT/tmp/batch" >> "$RUAB_ROOT/tmp/applied"
        grep -q '^add table ' "$RUAB_ROOT/tmp/batch" && : > "$RUAB_ROOT/tmp/nft_running"
        if [ -f "$RUAB_ROOT/tmp/nft_fail" ] && grep -q 'set i {' "$RUAB_ROOT/tmp/batch"; then
            rm -f "$RUAB_ROOT/tmp/nft_fail"
            exit 1
        fi
    ;;
    delete)
        [ "$*" = "delete table ip r" ] && rm -f "$RUAB_ROOT/tmp/nft_running"
    ;;
esac
exit 0
""",
            "ip": "#!/bin/sh\n[ \"$1 $2\" = \"-4 addr\" ] && printf '    inet 192.0.2.1/24 scope global eth0\\n'\nexit 0\n",
            "wget": """#!/bin/sh
printf 'wget %s\\n' "$*" >> "$RUAB_ROOT/tmp/wget.log"
[ ! -f "$RUAB_ROOT/tmp/download_fail" ] || exit 1
while [ $# -gt 0 ]; do
    if [ "$1" = "-O" ]; then
        cp "$RUAB_ROOT/tmp/${3##*/}" "$2"
        exit $?
    fi
    shift
done
exit 0
""",
            "logger": '#!/bin/sh\nprintf \'%s\\n\' "$*" >> "$RUAB_ROOT/tmp/logger.log"\n',
            "nslookup": "#!/bin/sh\nprintf 'Name: example.invalid\\nAddress: 192.0.2.111\\n'\n",
            "mv": """#!/bin/sh
if [ "${RUAB_FAIL_PROMOTE:-0}" = "1" ] && [ "$1" = "-f" ] && [ "$2" = "$RUAB_ROOT/var/ruantiblock/ruantiblock_user_instances.ip.tmp" ] && [ ! -e "$RUAB_ROOT/tmp/mv_failed" ]; then
    : > "$RUAB_ROOT/tmp/mv_failed"
    exit 1
fi
exec "$REAL_MV" "$@"
""",
        }
        for name, content in commands.items():
            path = self.root / "bin" / name
            path.write_text(content, newline="\n")
            path.chmod(0o755)
        dnsmasq = self.root / "etc/init.d/dnsmasq"
        dnsmasq.write_text(
            '#!/bin/sh\nprintf "dnsmasq %s\\n" "$*" >> "$RUAB_ROOT/tmp/dnsmasq.log"\n'
            'if [ -f "$RUAB_ROOT/tmp/dns_fail" ]; then rm "$RUAB_ROOT/tmp/dns_fail"; exit 1; fi\n',
            newline="\n",
        )
        dnsmasq.chmod(0o755)

    def write_config(self):
        (self.root / "etc/config/ruantiblock").write_text("config main 'config'\n\toption schema_version '3'\n")
        (self.root / "etc/ruantiblock/user_entries").write_text("local.example\n")
        (self.root / "etc/ruantiblock/bypass_entries").write_text("allowed.example\n192.0.2.10\n")
        (self.root / "usr/share/ruantiblock/config_script").write_text(
            f'''PATH="{self.shell_root}/bin:$PATH"
ENABLE_LOGGING=1
BLLIST_PRESET=ruantiblock-fqdn
BYPASS_MODE=1
USER_ENTRIES_REMOTE_DOWNLOAD_ATTEMPTS=2
USER_ENTRIES_REMOTE_DOWNLOAD_TIMEOUT=0
''',
            newline="\n",
        )

    def configure(self, settings):
        with (self.root / "usr/share/ruantiblock/config_script").open("a", newline="\n") as config:
            config.write(settings + "\n")

    def write_runtime(self, marker):
        payload = {
            "ruantiblock.ip": f"{marker}-main\n",
            "ruantiblock_bypass.ip": f"{marker}-bypass\n",
            "ruantiblock_user_instances.ip": f"{marker}-user\n",
            "update_status": f"1 2 3 {marker}-timestamp\n",
            "user_entries_status": f"4 5 6 {marker}-local\n",
        }
        for name, content in payload.items():
            (self.root / "var/ruantiblock" / name).write_text(content)
        dnsmasq = {
            "00-ruantiblock_bypass.dnsmasq": f"{marker}-bypass-dns\n",
            "01-ruantiblock_user_instances.dnsmasq": f"{marker}-user-dns\n",
            "02-ruantiblock.dnsmasq": f"{marker}-dns\n",
        }
        for name, content in dnsmasq.items():
            (self.root / "var/dnsmasq.d" / name).write_text(content)

    def runtime(self, name):
        directory = "var/dnsmasq.d" if name.endswith(".dnsmasq") else "var/ruantiblock"
        return self.root / directory / name

    def log(self, name):
        path = self.root / "tmp" / name
        return path.read_text() if path.exists() else ""

    def logged_events(self, priority):
        marker = f"-p user.{priority} "
        return [
            line.split(marker, 1)[1]
            for line in self.log("logger.log").splitlines()
            if marker in line
        ]

    def run_helper(self, operation):
        return subprocess.run(
            [SHELL, str(self.helper), operation],
            env=self.environment,
            capture_output=True,
            text=True,
        )

    def run_cli(self, action):
        return subprocess.run(
            [SHELL, str(self.main), action],
            env=self.environment,
            capture_output=True,
            text=True,
            timeout=30,
        )

    def test_stats_distinguish_a_failed_nft_query_from_a_stopped_service(self):
        nft = self.root / 'bin/nft'
        nft.write_text('''#!/bin/sh
if [ "$1" = list ]; then
    [ ! -e "$RUAB_ROOT/tmp/nft_running" ] || echo 'table ip r'
    exit 0
fi
echo 'Cannot read counters' >&2
exit 1
''', newline='\n')
        stopped = self.run_cli('html-info')
        self.assertEqual(stopped.stdout.strip(), '{"status":"disabled"}')
        (self.root / 'tmp/nft_running').touch()
        failed = self.run_cli('html-info')
        self.assertNotEqual(failed.returncode, 0)
        self.assertEqual(failed.stdout.strip(), '{"status":"error"}')
        self.assertIn('Cannot read counters', self.log('logger.log'))

    def test_stats_report_set_errors_without_partial_json(self):
        nft = self.root / 'bin/nft'
        nft.write_text('''#!/bin/sh
if [ "$*" = '-j list set ip r bd' ]; then
    echo 'Cannot read bypass addresses' >&2
    exit 1
fi
echo '{"nftables":[]}'
''', newline='\n')
        result = self.run_cli('html-info')
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(json.loads(result.stdout), {'status': 'error'})
        self.assertIn('Cannot read bypass addresses', self.log('logger.log'))

    def test_failed_background_update_visible_without_logging_and_cleared_after_success(self):
        self.configure('ENABLE_LOGGING=0\nENTRIES_REMOTE=https://example.invalid/missing')
        (self.root / 'tmp/nft_running').touch()
        nft = self.root / 'bin/nft'
        nft.write_text('#!/bin/sh\necho \'{"nftables":[]}\'\n', newline='\n')
        self.assertNotEqual(self.run_cli('update').returncode, 0)
        failed = json.loads(self.run_cli('html-info').stdout)
        self.assertIn('example.invalid/missing', ' '.join(failed['update_messages']))
        self.assertEqual(self.log('logger.log'), '')
        (self.root / 'tmp/missing').write_text('example.org\n')
        self.assertEqual(self.run_cli('update').returncode, 0)
        recovered = json.loads(self.run_cli('html-info').stdout)
        self.assertEqual(recovered['update_messages'], [])
        self.assertEqual(recovered['user_entries'][1]['fqdn'], 1)

    def test_interrupted_update_replaces_stale_messages_and_preserves_lists(self):
        self.configure('ENABLE_LOGGING=0')
        (self.root / 'tmp/nft_running').touch()
        nft = self.root / 'bin/nft'
        nft.write_text('#!/bin/sh\necho \'{"nftables":[]}\'\n', newline='\n')
        wget = self.root / 'bin/wget'
        for signal in ('INT', 'TERM', 'HUP'):
            with self.subTest(signal=signal):
                self.runtime('update_messages').write_text('previous failure\n')
                wget.write_text(f'''#!/bin/sh
printf 'Download interrupted at native source\\n' >&2
kill -{signal} "$(cat "$RUAB_ROOT/var/run/ruantiblock_update.pid")"
exit 1
''', newline='\n')
                result = self.run_cli('update')
                self.assertEqual(result.returncode, 130, result.stderr)
                self.assertIn('Update interrupted', result.stderr)
                data = json.loads(self.run_cli('html-info').stdout)
                self.assertIn('Update interrupted', ' '.join(data['update_messages']))
                self.assertNotIn('previous failure', data['update_messages'])
                self.assertFalse(self.runtime('update_messages.tmp').exists())
                self.assertEqual(self.runtime('ruantiblock.ip').read_text(), 'old-main\n')

    def test_start_restores_and_applies_snapshot_without_network_download(self):
        self.assertEqual(self.run_helper("save").returncode, 0)
        self.runtime("ruantiblock.ip").unlink()
        (self.root / "tmp/nft_running").unlink(missing_ok=True)
        (self.root / "var/run/ruantiblock_start.pid").unlink(missing_ok=True)

        started = self.run_cli("start")

        self.assertEqual(started.returncode, 0, started.stderr)
        self.assertEqual(self.runtime("ruantiblock.ip").read_text(), "old-main\n")
        self.assertEqual(self.runtime("update_status").read_text(), "1 2 3 old-timestamp\n")
        self.assertIn("old-main", self.log("applied"))
        self.assertEqual(self.logged_events("notice"), ["restored list snapshot"])
        self.assertEqual(self.runtime("user_entries_status").read_text(), "4 5 6 old-local\n")
        self.assertEqual(self.log("wget.log"), "")

    def test_update_always_downloads_and_fresh_cache_only_skips_write(self):
        (self.root / "tmp/nft_running").write_text("")

        first = self.run_cli("update")

        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertTrue(self.cache.is_file())
        self.assertEqual(self.runtime("ruantiblock.ip").read_text(), self.new_main)
        original = self.cache.read_bytes()
        original_mtime = self.cache.stat().st_mtime_ns
        newer = self.write_network("203.0.113.2")

        second = self.run_cli("update")

        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertEqual(self.log("wget.log").count("wget "), 6)
        self.assertEqual(self.runtime("ruantiblock.ip").read_text(), newer)
        self.assertEqual(self.cache.read_bytes(), original)
        self.assertEqual(self.cache.stat().st_mtime_ns, original_mtime)
        self.assertEqual(self.logged_events("notice").count("blacklist updated from network"), 2)
        self.assertEqual(self.logged_events("info").count("list snapshot updated"), 1)
        self.assertNotIn("update: network update", self.logged_events("notice"))
        self.assertNotIn("list snapshot write skipped", self.log("logger.log"))

    def test_failed_download_keeps_newer_runtime_and_preserves_failure_status(self):
        (self.root / "tmp/nft_running").write_text("")
        self.assertEqual(self.run_cli("update").returncode, 0)
        newer = self.write_network("203.0.113.3")
        self.assertEqual(self.run_cli("update").returncode, 0)
        cached_status = self.runtime("update_status").read_text()
        old_time = time.time() - 8 * 86400
        os.utime(self.cache, (old_time, old_time))
        (self.root / "tmp/download_fail").write_text("")

        failed = self.run_cli("update")

        self.assertNotEqual(failed.returncode, 0)
        self.assertEqual(self.runtime("ruantiblock.ip").read_text(), newer)
        self.assertEqual(self.runtime("update_status").read_text(), cached_status)
        self.assertEqual(self.cache.stat().st_mtime, old_time)
        self.assertIn("blacklist update failed; using runtime lists", self.logged_events("notice"))
        self.assertNotIn("restored list snapshot", self.logged_events("notice"))
        self.assertEqual(self.logged_events("notice").count("blacklist updated from network"), 2)
        self.assertEqual(self.log("wget.log").count("network.ip"), 4)

    def test_nftables_failure_preserves_runtime_and_cache(self):
        (self.root / "tmp/nft_running").write_text("")
        self.assertEqual(self.run_cli("update").returncode, 0)
        original = self.cache.read_bytes()
        self.write_network("203.0.113.44")
        (self.root / "tmp/nft_fail").write_text("")

        failed = self.run_cli("update")

        self.assertNotEqual(failed.returncode, 0)
        self.assertEqual(self.runtime("ruantiblock.ip").read_text(), self.new_main)
        self.assertEqual(self.cache.read_bytes(), original)
        applied = self.log("applied")
        self.assertIn("203.0.113.44", applied)
        self.assertGreater(applied.rfind("203.0.113.1"), applied.find("203.0.113.44"))
        self.assertEqual(self.logged_events("notice").count("blacklist update failed; using runtime lists"), 1)
        self.assertNotIn("restored list snapshot", self.logged_events("notice"))

    def test_first_failed_update_without_cache_preserves_all_runtime_files(self):
        (self.root / "tmp/nft_running").write_text("")
        names = (
            "ruantiblock.ip",
            "ruantiblock_bypass.ip",
            "ruantiblock_user_instances.ip",
            "00-ruantiblock_bypass.dnsmasq",
            "01-ruantiblock_user_instances.dnsmasq",
            "02-ruantiblock.dnsmasq",
            "update_status",
            "user_entries_status",
        )
        before = {name: self.runtime(name).read_bytes() for name in names}
        (self.root / "tmp/download_fail").write_text("")

        failed = self.run_cli("update")

        self.assertNotEqual(failed.returncode, 0)
        self.assertFalse(self.cache.exists())
        self.assertEqual({name: self.runtime(name).read_bytes() for name in names}, before)
        self.assertIn("old-main", self.log("applied"))
        self.assertIn("blacklist update failed; using runtime lists", self.logged_events("notice"))

    def test_partial_promotion_failure_rolls_back_without_cache(self):
        (self.root / "tmp/nft_running").write_text("")
        names = (
            "ruantiblock.ip",
            "ruantiblock_bypass.ip",
            "ruantiblock_user_instances.ip",
            "00-ruantiblock_bypass.dnsmasq",
            "01-ruantiblock_user_instances.dnsmasq",
            "02-ruantiblock.dnsmasq",
            "update_status",
            "user_entries_status",
        )
        before = {name: self.runtime(name).read_bytes() for name in names}
        self.environment["RUAB_FAIL_PROMOTE"] = "1"
        failed = self.run_cli("update")

        self.assertNotEqual(failed.returncode, 0)
        self.assertFalse(self.cache.exists())
        self.assertEqual({name: self.runtime(name).read_bytes() for name in names}, before)
        self.assertIn("blacklist update failed; using runtime lists", self.logged_events("notice"))

    def test_first_nftables_failure_without_runtime_lists_clears_partial_sets(self):
        (self.root / "tmp/nft_running").write_text("")
        for name in ("ruantiblock.ip", "ruantiblock_bypass.ip", "ruantiblock_user_instances.ip"):
            self.runtime(name).unlink()
        (self.root / "tmp/nft_fail").write_text("")

        failed = self.run_cli("update")

        self.assertNotEqual(failed.returncode, 0)
        self.assertFalse(self.runtime("ruantiblock.ip").exists())
        self.assertIn("flush set ip r c", self.log("nft.log") + self.log("applied"))
        self.assertIn("flush set ip r i", self.log("nft.log") + self.log("applied"))
        self.assertIn("blacklist update failed; using runtime lists", self.logged_events("notice"))

    def test_remote_parse_failure_keeps_runtime_without_promoting_partial_lists(self):
        (self.root / "tmp/nft_running").write_text("")
        self.assertEqual(self.run_cli("update").returncode, 0)
        self.write_network("203.0.113.66")
        self.configure("ENTRIES_REMOTE=https://example.invalid/broken")
        (self.root / "tmp/broken").write_text("# no entries\n")

        failed = self.run_cli("update")

        self.assertNotEqual(failed.returncode, 0)
        self.assertEqual(self.runtime("ruantiblock.ip").read_text(), self.new_main)
        self.assertNotIn("203.0.113.66", self.log("applied"))
        self.assertIn("example.invalid/broken", failed.stderr)
        self.assertEqual(self.logged_events("notice").count("blacklist update failed; using runtime lists"), 1)
        self.assertNotIn("restored list snapshot", self.logged_events("notice"))

    def test_failed_dnsmasq_activation_restores_previous_generation(self):
        (self.root / "tmp/nft_running").touch()
        (self.root / "tmp/dns_fail").touch()
        failed = self.run_cli("update")
        self.assertNotEqual(failed.returncode, 0)
        self.assertEqual(self.runtime("ruantiblock.ip").read_text(), "old-main\n")
        self.assertEqual(self.runtime("02-ruantiblock.dnsmasq").read_text(), "old-dns\n")
        self.assertEqual(self.runtime("user_entries_status").read_text(), "4 5 6 old-local\n")
        self.assertGreater(self.log("applied").rfind("old-main"), self.log("applied").find("203.0.113.1"))
        self.assertEqual(self.log("dnsmasq.log").count("restart"), 2)
        self.assertFalse(self.cache.exists())

    def test_download_proxy_is_cleared_on_failure(self):
        (self.root / "tmp/nft_running").touch()
        (self.root / "tmp/download_fail").touch()
        self.configure("ENABLE_BLLIST_PROXY=1")
        failed = self.run_cli("update")
        self.assertNotEqual(failed.returncode, 0)
        self.assertIn("add element ip r bllist_proxy { 192.0.2.111 }", self.log("nft.log"))
        self.assertIn("flush set ip r bllist_proxy", self.log("applied"))
        self.assertFalse(self.runtime("ruantiblock.ip.tmp").exists())

    def test_native_payloads_must_be_complete_before_publication(self):
        (self.root / "tmp/nft_running").touch()
        for name, value in (("network.ip", ""), ("network.status", "0 0 0"),
                            ("network.dnsmasq", ""), ("network.dnsmasq", "<html>error</html>")):
            with self.subTest(name=name, value=value):
                source = self.root / "tmp" / name
                original = source.read_bytes()
                source.write_text(value)
                failed = self.run_cli("update")
                source.write_bytes(original)
                self.assertNotEqual(failed.returncode, 0)
                self.assertEqual(self.runtime("ruantiblock.ip").read_text(), "old-main\n")
                self.assertFalse(self.cache.exists())
                self.assertNotIn("203.0.113.1", self.log("applied"))

    def test_native_supplements_are_included_but_not_in_upstream_counts(self):
        extra = self.new_main.split('table ip r {', 1)[1].replace('203.0.113.1', '203.0.113.2')
        (self.root / 'tmp/network.ip').write_text(self.new_main + 'table ip r {' + extra)
        (self.root / 'tmp/network.dnsmasq').write_text('nftset=/example.org/4#ip#r#d\nnftset=/extra.example/4#ip#r#d\n')
        result = self.run_cli('blacklist-files')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('203.0.113.2', self.runtime('ruantiblock.ip').read_text())
        self.assertIn('extra.example', self.runtime('02-ruantiblock.dnsmasq').read_text())

    def test_ip_only_preset_accepts_empty_dnsmasq_payload(self):
        self.configure("BLLIST_PRESET=ruantiblock-ip")
        (self.root / "tmp/network.dnsmasq").write_bytes(b"")
        (self.root / "tmp/network.status").write_text("1 1 0")
        result = self.run_cli("blacklist-files")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.runtime("02-ruantiblock.dnsmasq").read_bytes(), b"")
        self.assertEqual(self.runtime("ruantiblock.ip").read_text(), self.new_main)
        self.assertIn("local.example", self.runtime("01-ruantiblock_user_instances.dnsmasq").read_text())
        self.assertIn("allowed.example", self.runtime("00-ruantiblock_bypass.dnsmasq").read_text())

    def test_local_only_skips_downloads_and_clears_disabled_lists(self):
        self.configure("BLLIST_PRESET=none\nBYPASS_MODE=0")
        result = self.run_cli("blacklist-files")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.log("wget.log"), "")
        self.assertEqual(self.runtime("ruantiblock.ip").read_bytes(), b"")
        self.assertEqual(self.runtime("00-ruantiblock_bypass.dnsmasq").read_bytes(), b"")
        self.assertNotIn("192.0.2.10", self.runtime("ruantiblock_bypass.ip").read_text())
        self.assertIn("local.example", self.runtime("01-ruantiblock_user_instances.dnsmasq").read_text())

    def test_missing_runtime_recovers_snapshot_after_failed_update(self):
        (self.root / "tmp/nft_running").touch()
        self.assertEqual(self.run_helper("save").returncode, 0)
        self.runtime("ruantiblock.ip").unlink()
        (self.root / "tmp/download_fail").touch()
        self.assertNotEqual(self.run_cli("update").returncode, 0)
        self.assertEqual(self.runtime("ruantiblock.ip").read_text(), "old-main\n")
        self.assertIn("old-main", self.log("applied"))
        self.assertIn("blacklist update failed; using list snapshot", self.logged_events("notice"))

    def test_unwritable_cache_does_not_fail_successful_network_update(self):
        (self.root / "tmp/nft_running").write_text("")
        self.cache.parent.mkdir(parents=True)
        self.cache.mkdir()

        updated = self.run_cli("update")

        self.assertEqual(updated.returncode, 0, updated.stderr)
        self.assertIn("Warning:", updated.stderr)
        self.assertEqual(self.runtime("ruantiblock.ip").read_text(), self.new_main)
        self.assertTrue(self.cache.is_dir())
        self.assertEqual(self.logged_events("notice").count("blacklist updated from network"), 1)
        self.assertNotIn("list snapshot updated", self.logged_events("info"))
        self.assertEqual(self.logged_events("warning"), ["list snapshot update failed"])

    def test_corrupt_cache_warns_at_start_and_successful_update_replaces_it(self):
        self.assertEqual(self.run_helper("save").returncode, 0)
        self.cache.write_bytes(b"corrupt")
        self.runtime("user_entries_status").unlink()
        (self.root / "tmp/nft_running").unlink(missing_ok=True)

        started = self.run_cli("start")

        self.assertEqual(started.returncode, 0, started.stderr)
        self.assertIn("corrupt", started.stderr.lower())
        self.assertEqual(self.runtime("ruantiblock.ip").read_text(), "old-main\n")
        self.assertNotIn("restored list snapshot", self.logged_events("notice"))
        self.assertEqual(self.logged_events("warning"), ["list snapshot unavailable; using runtime lists"])

        updated = self.run_cli("update")

        self.assertEqual(updated.returncode, 0, updated.stderr)
        self.assertEqual(self.cache.read_bytes()[:2], b"\x1f\x8b")
        self.assertEqual(self.run_helper("restore").returncode, 0)
        self.assertEqual(self.logged_events("notice").count("blacklist updated from network"), 1)
        self.assertEqual(self.logged_events("info").count("list snapshot updated"), 1)

    def test_old_cache_never_suppresses_network_update_and_is_replaced(self):
        (self.root / "tmp/nft_running").write_text("")
        self.assertEqual(self.run_cli("update").returncode, 0)
        old_time = time.time() - 604800
        os.utime(self.cache, (old_time, old_time))
        replacement = self.write_network("203.0.113.55")

        updated = self.run_cli("update")

        self.assertEqual(updated.returncode, 0, updated.stderr)
        self.assertEqual(self.log("wget.log").count("wget "), 6)
        self.assertGreater(self.cache.stat().st_mtime, old_time)
        self.assertEqual(self.runtime("ruantiblock.ip").read_text(), replacement)
        self.runtime("ruantiblock.ip").write_text("discard\n")
        self.assertEqual(self.run_helper("restore").returncode, 0)
        self.assertEqual(self.runtime("ruantiblock.ip").read_text(), replacement)
        self.assertEqual(self.logged_events("info").count("list snapshot updated"), 2)

    def test_force_update_stages_before_publish(self):
        (self.root / "tmp/nft_running").write_text("")

        updated = self.run_cli("force-update")

        self.assertEqual(updated.returncode, 0, updated.stderr)
        self.assertIn("ruantiblock.ip.tmp", self.log("wget.log"))
        self.assertIn("203.0.113.1", self.log("applied"))
        self.assertFalse(self.runtime("ruantiblock.ip.tmp").exists())
        self.assertFalse(self.runtime("02-ruantiblock.dnsmasq.tmp").exists())
        self.assertEqual(self.logged_events("notice").count("blacklist updated from network"), 1)
        self.assertEqual(self.logged_events("info").count("list snapshot updated"), 1)

    def test_changed_inputs_replace_fresh_cache_after_successful_update(self):
        (self.root / "tmp/nft_running").write_text("")
        self.assertEqual(self.run_cli("update").returncode, 0)
        original = self.cache.read_bytes()
        (self.root / "etc/ruantiblock/user_entries").write_text("different.example\n")
        replacement = self.write_network("203.0.113.88")

        updated = self.run_cli("update")

        self.assertEqual(updated.returncode, 0, updated.stderr)
        self.assertNotEqual(self.cache.read_bytes(), original)
        self.runtime("ruantiblock.ip").write_text("discard\n")
        self.assertEqual(self.run_helper("restore").returncode, 0)
        self.assertEqual(self.runtime("ruantiblock.ip").read_text(), replacement)
        self.assertEqual(self.logged_events("info").count("list snapshot updated"), 2)

    def test_failed_update_does_not_restore_incompatible_cache(self):
        (self.root / "tmp/nft_running").write_text("")
        self.assertEqual(self.run_cli("update").returncode, 0)
        before = {name: self.runtime(name).read_bytes() for name in (
            "ruantiblock.ip",
            "ruantiblock_bypass.ip",
            "ruantiblock_user_instances.ip",
            "02-ruantiblock.dnsmasq",
            "update_status",
        )}
        (self.root / "etc/ruantiblock/user_entries").write_text("different.example\n")
        (self.root / "tmp/download_fail").write_text("")

        failed = self.run_cli("update")

        self.assertNotEqual(failed.returncode, 0)
        self.assertIn("incompatible", self.run_helper("restore").stderr.lower())
        self.assertEqual({name: self.runtime(name).read_bytes() for name in before}, before)
        self.assertIn("blacklist update failed; using runtime lists", self.logged_events("notice"))

    def test_missing_cache_startup_uses_runtime_without_warning(self):
        (self.root / "tmp/nft_running").unlink(missing_ok=True)

        started = self.run_cli("start")

        self.assertEqual(started.returncode, 0, started.stderr)
        self.assertNotIn("warning", started.stderr.lower())
        self.assertEqual(self.runtime("ruantiblock.ip").read_text(), "old-main\n")
        self.assertIn("old-main", self.log("applied"))
        self.assertEqual(self.logged_events("notice"), [])
        self.assertEqual(self.logged_events("warning"), [])

    def test_update_preserves_dnsmasq_set_and_stages_dnsmasq_outside_confdir(self):
        (self.root / "tmp/nft_running").write_text("")

        updated = self.run_cli("update")

        self.assertEqual(updated.returncode, 0, updated.stderr)
        self.assertNotIn("flush set ip r d", self.log("nft.log") + self.log("applied"))
        self.assertIn(f"-O {self.shell_root}/var/ruantiblock/02-ruantiblock.dnsmasq.tmp", self.log("wget.log"))
        self.assertEqual(
            sorted(p.name for p in (self.root / "var/dnsmasq.d").iterdir()),
            [
                "00-ruantiblock_bypass.dnsmasq",
                "01-ruantiblock_user_instances.dnsmasq",
                "02-ruantiblock.dnsmasq",
            ],
        )

    def test_init_start_restarts_dnsmasq_before_background_update_and_keeps_cur_confdir(self):
        init_script = ROOT / "ruantiblock/files/etc/init.d/ruantiblock"
        probe = self.root / "tmp/init_probe.sh"
        probe.write_text(
            f'''#!/bin/sh
set -eu
VAR_DIR="{self.shell_root}/tmp"
UBUS_ATTEMPTS=1
APP_NAME="ruantiblock"
APP_EXEC="{self.shell_root}/tmp/mock_ruab"
mkdir -p "{self.shell_root}/tmp/dnsmasq.d"
ubus() {{
    printf '{{"dnsmasq":{{"instances":{{"cfg01":{{"mount":{{"/tmp/dnsmasq.cfg01.d":"0"}}}},"cfg02":{{"mount":{{"/tmp/dnsmasq.cfg02.d":"0"}}}}}}}}}}\\n'
}}
jsonfilter() {{
    printf "VAR='/tmp/dnsmasq.cfg01.d'; VAR='/tmp/dnsmasq.cfg02.d';"
}}
eval "$(awk '/^get_dnsmasq_confdir\\(\\)/,/^\\}}/' "{init_script.as_posix()}")"
dir=$(get_dnsmasq_confdir "/tmp/dnsmasq.cfg02.d")
printf '%s\\n' "$dir"
''',
            newline="\n",
        )
        probe.chmod(0o755)
        result = subprocess.run([SHELL, str(probe)], env=self.environment, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "/tmp/dnsmasq.cfg02.d")

        # Verify init.d start always calls dnsmasq restart even when update_at_startup=1
        start_body = init_script.read_text()
        self.assertIn("_start_rc=$?", start_body)
        self.assertLess(
            start_body.index("/etc/init.d/dnsmasq restart"),
            start_body.index("$APP_EXEC update"),
        )

    def test_stop_saves_dynamic_dnsmasq_sets_and_start_restores_and_flushes_conntrack(self):
        (self.root / "tmp/nft_running").write_text("")
        (self.root / "tmp/dynamic").write_text(
            "table ip r {\n    set d {\n        type ipv4_addr\n        flags dynamic,timeout\n"
            "        timeout 1d\n        elements = { 142.250.74.14 expires 23h15m3s,\n"
            "                     173.194.222.100 timeout 1d expires 1h10m }\n    }\n}\n"
        )
        conntrack_bin = self.root / "bin/conntrack"
        conntrack_bin.write_text('#!/bin/sh\nprintf "conntrack %s\\n" "$*" >> "$RUAB_ROOT/tmp/conntrack.log"\n', newline="\n")
        conntrack_bin.chmod(0o755)

        stopped = self.run_cli("stop")
        self.assertEqual(stopped.returncode, 0, stopped.stderr)
        saved_sets = self.root / "etc/ruantiblock/cache/dnsmasq_sets.nft"
        self.assertTrue(saved_sets.is_file())
        self.assertIn("142.250.74.14", saved_sets.read_text())
        self.assertIn("173.194.222.100", saved_sets.read_text())
        with saved_sets.open("a") as saved:
            saved.write(f"d 192.0.2.99 {int(time.time()) - 90000}\n")
        self.assertIn("nft delete table inet ruab_bootguard", self.log("nft.log"))

        started = self.run_cli("start")
        self.assertEqual(started.returncode, 0, started.stderr)
        self.assertIn("142.250.74.14", self.log("applied"))
        self.assertIn("173.194.222.100", self.log("applied"))
        self.assertNotIn("192.0.2.99", self.log("applied"))
        self.assertIn("conntrack -F", self.log("conntrack.log"))

        destroyed = self.run_cli("destroy")
        self.assertEqual(destroyed.returncode, 0, destroyed.stderr)
        self.assertFalse(saved_sets.exists())

    def test_bootguard_blocks_lan_until_stopped_and_respects_disabled_service(self):
        bootguard = ROOT / "ruantiblock/files/etc/init.d/ruantiblock-bootguard"
        probe = self.root / "tmp/bootguard_probe.sh"
        probe.write_text(
            f'''#!/bin/sh
set -eu
GUARD_TABLE="inet ruab_bootguard"
GUARD_TIMEOUT=1
RUAB_INIT="{self.shell_root}/tmp/mock_ruab_init"
RUAB_EXEC="{self.shell_root}/tmp/mock_ruab_exec"
cat > "$RUAB_INIT" <<'EOF'
#!/bin/sh
[ "$1" = "enabled" ] && [ -f "{self.shell_root}/tmp/ruab_enabled" ]
EOF
cat > "$RUAB_EXEC" <<'EOF'
#!/bin/sh
echo 2
EOF
chmod +x "$RUAB_INIT" "$RUAB_EXEC"
uci() {{ echo "br-lan"; }}
nft() {{
    printf 'nft %s\\n' "$*" >> "{self.shell_root}/tmp/bg_nft.log"
    if [ "$1" = "-f" ] && [ "$2" = "-" ]; then
        cat >> "{self.shell_root}/tmp/bg_rules.nft"
    fi
}}
. "{bootguard.as_posix()}"
GUARD_TIMEOUT=1
RUAB_INIT="{self.shell_root}/tmp/mock_ruab_init"
RUAB_EXEC="{self.shell_root}/tmp/mock_ruab_exec"
# Disabled -> no-op
start
[ ! -s "{self.shell_root}/tmp/bg_rules.nft" ]
# Enabled -> installs guard
: > "{self.shell_root}/tmp/ruab_enabled"
start
grep -q 'iifname "br-lan" oifname != "br-lan" reject' "{self.shell_root}/tmp/bg_rules.nft"
grep -q 'th dport 53 reject' "{self.shell_root}/tmp/bg_rules.nft"
stop
grep -q 'nft delete table inet ruab_bootguard' "{self.shell_root}/tmp/bg_nft.log"
''',
            newline="\n",
        )
        probe.chmod(0o755)
        result = subprocess.run([SHELL, str(probe)], env=self.environment, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_restart_keeps_runtime_newer_than_snapshot(self):
        (self.root / "tmp/nft_running").touch()
        self.assertEqual(self.run_helper("save").returncode, 0)
        self.write_runtime("fresh")
        restarted = self.run_cli("restart")
        self.assertEqual(restarted.returncode, 0, restarted.stderr)
        self.assertEqual(self.runtime("ruantiblock.ip").read_text(), "fresh-main\n")
        self.assertIn("fresh-main", self.log("applied"))
        self.assertNotIn("old-main", self.log("applied"))
        self.assertEqual(self.log("wget.log"), "")

    def test_stale_pid_files_are_recovered(self):
        (self.root / "var/run/ruantiblock_start.pid").write_text("999999\n")
        (self.root / "var/run/ruantiblock_update.pid").write_text("999999\n")
        started = self.run_cli("start")
        self.assertEqual(started.returncode, 0, started.stderr)
        self.assertFalse((self.root / "var/run/ruantiblock_start.pid").exists())

        updated = self.run_cli("update")
        self.assertEqual(updated.returncode, 0, updated.stderr)

    def test_start_batches_nft_setup_atomically_with_performance_policy(self):
        (self.root / "tmp/nft_running").unlink(missing_ok=True)

        started = self.run_cli("start")

        self.assertEqual(started.returncode, 0, started.stderr)
        # No per-rule `nft add ...` forks during start; all batched into one `nft -f` file
        nft_lines = self.log("nft.log").splitlines()
        self.assertFalse(any(line.startswith("nft add ") for line in nft_lines), nft_lines)
        applied = self.log("applied")
        self.assertIn("add table ip r", applied)
        self.assertNotIn("policy memory;", applied)
        self.assertIn("timeout 24h;", applied)
        self.assertIn("tproxy to :1100", applied)

    def test_reload_routes_refreshes_routes_without_deleting_nft_chains(self):
        (self.root / "tmp/nft_running").write_text("")
        ip_bin = self.root / "bin/ip"
        ip_bin.write_text(
            """#!/bin/sh
printf 'ip %s\\n' "$*" >> "$RUAB_ROOT/tmp/ip.log"
[ "$1 $2" = "-4 addr" ] && printf '    inet 192.0.2.1/24 scope global eth0\\n'
exit 0
""",
            newline="\n",
        )
        ip_bin.chmod(0o755)

        reloaded = self.run_cli("reload-routes")

        self.assertEqual(reloaded.returncode, 0, reloaded.stderr)
        self.assertNotIn("delete chain", self.log("nft.log"))
        self.assertIn("ip -4 rule add priority 1000 fwmark 8 table 201", self.log("ip.log"))
        self.assertIn("ip -4 route replace local default dev lo table 201", self.log("ip.log"))


if __name__ == "__main__":
    unittest.main()
