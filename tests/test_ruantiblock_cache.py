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
            "etc/ruantiblock/user_instances",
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
        (self.root / "tmp/network.ip").write_text("new-main\n")
        (self.root / "tmp/network.dnsmasq").write_text("new-dns\n")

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
        for name in ("nft_functions", "user_instances_common", "info_output"):
            shutil.copy2(
                ROOT / "ruantiblock/files/usr/share/ruantiblock" / name,
                self.root / "usr/share/ruantiblock" / name,
            )
        (self.root / "usr/share/ruantiblock/blacklist_sources").write_text("")
        (self.root / "usr/libexec/ruantiblock/parser").write_text(
            """#!/bin/sh
printf 'parser staging=%s\\n' "$ENABLE_TMP_DOWNLOADS" >> "$RUAB_ROOT/tmp/parser.log"
$WGET_CMD https://example.invalid/list "$RUAB_ROOT/tmp/downloaded" || exit 1
[ ! -f "$RUAB_ROOT/tmp/parse_fail" ] || exit 1
cp "$RUAB_ROOT/tmp/network.ip" "$IP_DATA_FILE"
cp "$RUAB_ROOT/tmp/network.dnsmasq" "$DNSMASQ_DATA_FILE"
printf '7 8 9' > "$UPDATE_STATUS_FILE"
"""
        )
        (self.root / "usr/libexec/ruantiblock/ruab_parser_user_entries").write_text(
            """#!/bin/sh
: > "$I_IP_DATA_FILE"
: > "$I_DNSMASQ_DATA_FILE"
printf '0 0 0 local\\n' > "$I_USER_ENTRIES_STATUS_FILE"
"""
        )
        for path in (
            self.main,
            self.helper,
            self.root / "usr/libexec/ruantiblock/parser",
            self.root / "usr/libexec/ruantiblock/ruab_parser_user_entries",
        ):
            path.chmod(0o755)

    def write_commands(self):
        commands = {
            "nft": """#!/bin/sh
printf 'nft %s\\n' "$*" >> "$RUAB_ROOT/tmp/nft.log"
case "$1" in
    -c)
        [ -f "$RUAB_ROOT/tmp/nft_running" ]
        exit $?
    ;;
    -f)
        if [ "$2" = "-" ]; then
            cat >> "$RUAB_ROOT/tmp/applied"
        else
            cat "$2" >> "$RUAB_ROOT/tmp/applied"
            grep -q '^add table ' "$2" && : > "$RUAB_ROOT/tmp/nft_running"
        fi
        if [ -f "$RUAB_ROOT/tmp/nft_fail" ]; then
            case "$2" in
                *ruantiblock.ip*)
                    rm -f "$RUAB_ROOT/tmp/nft_fail"
                    exit 1
                ;;
            esac
        fi
    ;;
    add)
        if [ "$2" = "table" ]; then
            : > "$RUAB_ROOT/tmp/nft_running"
        fi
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
        printf 'downloaded\\n' > "$2"
        exit 0
    fi
    shift
done
exit 0
""",
            "logger": '#!/bin/sh\nprintf \'%s\\n\' "$*" >> "$RUAB_ROOT/tmp/logger.log"\n',
            "nslookup": "#!/bin/sh\nexit 0\n",
            "which": """#!/bin/sh
case "$1" in
    nft|wget|nslookup|ip|logger|uci) printf '%s/bin/%s\\n' "$RUAB_ROOT" "$1" ;;
    *) command -v "$1" ;;
esac
""",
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
            path.write_text(content)
            path.chmod(0o755)
        dnsmasq = self.root / "etc/init.d/dnsmasq"
        dnsmasq.write_text('#!/bin/sh\nprintf "dnsmasq %s\\n" "$*" >> "$RUAB_ROOT/tmp/dnsmasq.log"\n')
        dnsmasq.chmod(0o755)

    def write_config(self):
        (self.root / "etc/config/ruantiblock").write_text("config ruantiblock 'config'\n")
        (self.root / "etc/ruantiblock/bypass_entries").write_text("allowed.example\n192.0.2.10\n")
        root = self.shell_root
        (self.root / "etc/ruantiblock/ruantiblock.conf").write_text(
            f'''DATA_DIR="{root}/var/ruantiblock"
MODULES_DIR="{root}/usr/libexec/ruantiblock"
RUN_FILES_DIR="{root}/var/run"
DNSMASQ_CONFDIR="{root}/var/dnsmasq.d"
DNSMASQ_RESTART_CMD="{root}/etc/init.d/dnsmasq restart"
HTML_DIR="{root}/www"
ENABLE_LOGGING=1
PATH="{root}/bin:$PATH"
ENABLE_HTML_INFO=0
BLLIST_PRESET=test
BLLIST_MODULE="{root}/usr/libexec/ruantiblock/parser"
MODULE_RUN_ATTEMPTS=1
MODULE_RUN_TIMEOUT=0
USER_INSTANCES_MAX=5
NFTSET_CLEAR_SETS=0
VPN_ROUTE_CHECK=0
''',
            newline="\n",
        )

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

    def test_start_restores_and_applies_snapshot_without_network_download(self):
        self.assertEqual(self.run_helper("save").returncode, 0)
        self.write_runtime("volatile")
        (self.root / "tmp/nft_running").unlink(missing_ok=True)
        (self.root / "var/run/ruantiblock_start.pid").unlink(missing_ok=True)
        (self.root / "var/run/ruantiblock.instances").unlink(missing_ok=True)

        started = self.run_cli("start")

        self.assertEqual(started.returncode, 0, started.stderr)
        self.assertEqual(self.runtime("ruantiblock.ip").read_text(), "old-main\n")
        self.assertEqual(self.runtime("update_status").read_text(), "1 2 3 old-timestamp\n")
        self.assertIn("old-main", self.log("applied"))
        self.assertEqual(self.logged_events("notice"), ["blacklist restored from cache"])
        self.assertEqual(self.log("parser.log"), "")
        self.assertEqual(self.log("wget.log"), "")

    def test_update_always_downloads_and_fresh_cache_only_skips_write(self):
        (self.root / "tmp/nft_running").write_text("")

        first = self.run_cli("update")

        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertTrue(self.cache.is_file())
        self.assertEqual(self.runtime("ruantiblock.ip").read_text(), "new-main\n")
        original = self.cache.read_bytes()
        original_mtime = self.cache.stat().st_mtime_ns
        (self.root / "tmp/network.ip").write_text("newer-main\n")

        second = self.run_cli("update")

        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertEqual(self.log("wget.log").count("wget "), 2)
        self.assertEqual(self.runtime("ruantiblock.ip").read_text(), "newer-main\n")
        self.assertEqual(self.cache.read_bytes(), original)
        self.assertEqual(self.cache.stat().st_mtime_ns, original_mtime)
        self.assertEqual(self.logged_events("notice").count("blacklist updated from network"), 2)
        self.assertEqual(self.logged_events("info").count("list cache updated"), 1)
        self.assertNotIn("update: network update", self.logged_events("notice"))
        self.assertNotIn("list cache write skipped", self.log("logger.log"))

    def test_failed_download_restores_old_cache_and_preserves_failure_status(self):
        (self.root / "tmp/nft_running").write_text("")
        self.assertEqual(self.run_cli("update").returncode, 0)
        cached_status = self.runtime("update_status").read_text()
        old_time = time.time() - 8 * 86400
        os.utime(self.cache, (old_time, old_time))
        (self.root / "tmp/download_fail").write_text("")

        failed = self.run_cli("update")

        self.assertNotEqual(failed.returncode, 0)
        self.assertEqual(self.runtime("ruantiblock.ip").read_text(), "new-main\n")
        self.assertEqual(self.runtime("update_status").read_text(), cached_status)
        self.assertEqual(self.cache.stat().st_mtime, old_time)
        self.assertEqual(self.logged_events("notice").count("blacklist update failed; using cache"), 1)
        self.assertNotIn("blacklist restored from cache", self.logged_events("notice"))
        self.assertEqual(self.logged_events("notice").count("blacklist updated from network"), 1)
        self.assertIn("staging=1", self.log("parser.log"))


    def test_nftables_failure_restores_cache_and_reapplies_it(self):
        (self.root / "tmp/nft_running").write_text("")
        self.assertEqual(self.run_cli("update").returncode, 0)
        original = self.cache.read_bytes()
        (self.root / "tmp/network.ip").write_text("unapplied-main\n")
        (self.root / "tmp/nft_fail").write_text("")

        failed = self.run_cli("update")

        self.assertNotEqual(failed.returncode, 0)
        self.assertEqual(self.runtime("ruantiblock.ip").read_text(), "new-main\n")
        self.assertEqual(self.cache.read_bytes(), original)
        applied = self.log("applied")
        self.assertIn("unapplied-main", applied)
        self.assertGreater(applied.rfind("new-main"), applied.find("unapplied-main"))
        self.assertEqual(self.logged_events("notice").count("blacklist update failed; using cache"), 1)
        self.assertNotIn("blacklist restored from cache", self.logged_events("notice"))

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
        self.assertGreaterEqual(self.log("nft.log").count("flush set"), 2)
        self.assertIn("blacklist update failed; using runtime lists", self.logged_events("notice"))

    def test_parse_failure_restores_cache_without_promoting_partial_lists(self):
        (self.root / "tmp/nft_running").write_text("")
        self.assertEqual(self.run_cli("update").returncode, 0)
        (self.root / "tmp/network.ip").write_text("partial-main\n")
        (self.root / "tmp/parse_fail").write_text("")

        failed = self.run_cli("update")

        self.assertNotEqual(failed.returncode, 0)
        self.assertEqual(self.runtime("ruantiblock.ip").read_text(), "new-main\n")
        self.assertNotIn("partial-main", self.log("applied"))
        self.assertEqual(self.logged_events("notice").count("blacklist update failed; using cache"), 1)
        self.assertNotIn("blacklist restored from cache", self.logged_events("notice"))

    def test_unwritable_cache_does_not_fail_successful_network_update(self):
        (self.root / "tmp/nft_running").write_text("")
        self.cache.parent.mkdir(parents=True)
        self.cache.mkdir()

        updated = self.run_cli("update")

        self.assertEqual(updated.returncode, 0, updated.stderr)
        self.assertIn("Warning:", updated.stderr)
        self.assertEqual(self.runtime("ruantiblock.ip").read_text(), "new-main\n")
        self.assertTrue(self.cache.is_dir())
        self.assertEqual(self.logged_events("notice").count("blacklist updated from network"), 1)
        self.assertNotIn("list cache updated", self.logged_events("info"))
        self.assertEqual(self.logged_events("warning"), ["list cache update failed"])

    def test_corrupt_cache_warns_at_start_and_successful_update_replaces_it(self):
        self.assertEqual(self.run_helper("save").returncode, 0)
        self.cache.write_bytes(b"corrupt")
        (self.root / "tmp/nft_running").unlink(missing_ok=True)

        started = self.run_cli("start")

        self.assertEqual(started.returncode, 0, started.stderr)
        self.assertIn("corrupt", started.stderr.lower())
        self.assertEqual(self.runtime("ruantiblock.ip").read_text(), "old-main\n")
        self.assertNotIn("blacklist restored from cache", self.logged_events("notice"))
        self.assertEqual(self.logged_events("warning"), ["list snapshot unavailable; using runtime lists"])

        updated = self.run_cli("update")

        self.assertEqual(updated.returncode, 0, updated.stderr)
        self.assertEqual(self.cache.read_bytes()[:2], b"\x1f\x8b")
        self.assertEqual(self.run_helper("restore").returncode, 0)
        self.assertEqual(self.logged_events("notice").count("blacklist updated from network"), 1)
        self.assertEqual(self.logged_events("info").count("list cache updated"), 1)

    def test_old_cache_never_suppresses_network_update_and_is_replaced(self):
        (self.root / "tmp/nft_running").write_text("")
        self.assertEqual(self.run_cli("update").returncode, 0)
        old_time = time.time() - 604800
        os.utime(self.cache, (old_time, old_time))
        (self.root / "tmp/network.ip").write_text("old-cache-new-network\n")

        updated = self.run_cli("update")

        self.assertEqual(updated.returncode, 0, updated.stderr)
        self.assertEqual(self.log("wget.log").count("wget "), 2)
        self.assertGreater(self.cache.stat().st_mtime, old_time)
        self.assertEqual(self.runtime("ruantiblock.ip").read_text(), "old-cache-new-network\n")
        self.runtime("ruantiblock.ip").write_text("discard\n")
        self.assertEqual(self.run_helper("restore").returncode, 0)
        self.assertEqual(self.runtime("ruantiblock.ip").read_text(), "old-cache-new-network\n")
        self.assertEqual(self.logged_events("info").count("list cache updated"), 2)

    def test_force_update_forces_staging_despite_legacy_option(self):
        (self.root / "tmp/nft_running").write_text("")

        updated = self.run_cli("force-update")

        self.assertEqual(updated.returncode, 0, updated.stderr)
        self.assertIn("staging=1", self.log("parser.log"))
        self.assertIn("ruantiblock.ip.tmp", self.log("nft.log"))
        self.assertFalse(self.runtime("ruantiblock.ip.tmp").exists())
        self.assertFalse(self.runtime("02-ruantiblock.dnsmasq.tmp").exists())
        self.assertEqual(self.logged_events("notice").count("blacklist updated from network"), 1)
        self.assertEqual(self.logged_events("info").count("list cache updated"), 1)

    def test_changed_inputs_replace_fresh_cache_after_successful_update(self):
        (self.root / "tmp/nft_running").write_text("")
        self.assertEqual(self.run_cli("update").returncode, 0)
        original = self.cache.read_bytes()
        config = self.root / "etc/ruantiblock/ruantiblock.conf"
        config.write_text(config.read_text() + "BLLIST_MIN_ENTRIES=1\n", newline="\n")
        (self.root / "tmp/network.ip").write_text("changed-input-main\n")

        updated = self.run_cli("update")

        self.assertEqual(updated.returncode, 0, updated.stderr)
        self.assertNotEqual(self.cache.read_bytes(), original)
        self.runtime("ruantiblock.ip").write_text("discard\n")
        self.assertEqual(self.run_helper("restore").returncode, 0)
        self.assertEqual(self.runtime("ruantiblock.ip").read_text(), "changed-input-main\n")
        self.assertEqual(self.logged_events("info").count("list cache updated"), 2)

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
        config = self.root / "etc/ruantiblock/ruantiblock.conf"
        config.write_text(config.read_text() + "BLLIST_MIN_ENTRIES=1\n", newline="\n")
        (self.root / "tmp/download_fail").write_text("")

        failed = self.run_cli("update")

        self.assertNotEqual(failed.returncode, 0)
        self.assertIn("incompatible", failed.stderr.lower())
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
        # Verify parser sees DNSMASQ_DATA_FILE inside DATA_DIR, not DNSMASQ_CONFDIR
        parser = self.root / "usr/libexec/ruantiblock/parser"
        parser.write_text(
            parser.read_text()
            + 'printf "dnsmasq_stage=%s\\n" "$DNSMASQ_DATA_FILE" >> "$RUAB_ROOT/tmp/parser.log"\n'
        )
        parser.chmod(0o755)

        updated = self.run_cli("update")

        self.assertEqual(updated.returncode, 0, updated.stderr)
        for set_name in ("c", "i", "d", "onion"):
            self.assertNotIn(f"flush set ip r {set_name}", self.log("nft.log"))
        self.assertIn(f"dnsmasq_stage={self.shell_root}/var/ruantiblock/02-ruantiblock.dnsmasq.tmp", self.log("parser.log"))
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
        nft_bin = self.root / "bin/nft"
        nft_bin.write_text(
            """#!/bin/sh
printf 'nft %s\\n' "$*" >> "$RUAB_ROOT/tmp/nft.log"
case "$1" in
    -c)
        [ -f "$RUAB_ROOT/tmp/nft_running" ]
        exit $?
    ;;
    list)
        if [ "$2" = "set" ] && [ "$5" = "d" ]; then
            cat <<'EOF'
table ip r {
    set d {
        type ipv4_addr
        size 65535
        flags dynamic,timeout
        timeout 2h30m
        elements = { 142.250.74.14 expires 2h15m3s,
                     173.194.222.100 timeout 2h30m expires 1h10m }
    }
}
EOF
        fi
    ;;
    -f)
        if [ "$2" != "-" ]; then
            cat "$2" >> "$RUAB_ROOT/tmp/applied"
            grep -q '^add table ' "$2" && : > "$RUAB_ROOT/tmp/nft_running"
        else
            cat >> "$RUAB_ROOT/tmp/applied"
        fi
    ;;
    add)
        [ "$2" = "table" ] && : > "$RUAB_ROOT/tmp/nft_running"
    ;;
    delete)
        [ "$2" = "chain" ] && rm -f "$RUAB_ROOT/tmp/nft_running"
    ;;
esac
exit 0
""",
            newline="\n",
        )
        nft_bin.chmod(0o755)
        conntrack_bin = self.root / "bin/conntrack"
        conntrack_bin.write_text('#!/bin/sh\nprintf "conntrack %s\\n" "$*" >> "$RUAB_ROOT/tmp/conntrack.log"\n', newline="\n")
        conntrack_bin.chmod(0o755)

        stopped = self.run_cli("stop")
        self.assertEqual(stopped.returncode, 0, stopped.stderr)
        saved_sets = self.root / "etc/ruantiblock/cache/dnsmasq_sets.nft"
        self.assertTrue(saved_sets.is_file())
        self.assertEqual(
            saved_sets.read_text().strip(),
            "add element ip r d { 142.250.74.14,173.194.222.100 }",
        )
        self.assertIn("nft delete table inet ruab_bootguard", self.log("nft.log"))

        started = self.run_cli("start")
        self.assertEqual(started.returncode, 0, started.stderr)
        self.assertIn("add element ip r d { 142.250.74.14,173.194.222.100 }", self.log("applied"))
        self.assertIn("dynamic dnsmasq sets restored", self.logged_events("info"))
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

    def test_stale_pid_files_are_recovered_and_route_check_exec_is_invoked(self):
        (self.root / "var/run/ruantiblock_start.pid").write_text("999999\n")
        (self.root / "var/run/ruantiblock_update.pid").write_text("999999\n")
        route_check = self.root / "usr/libexec/ruantiblock/ruab_route_check"
        route_check.write_text('#!/bin/sh\nprintf "route_check %s\\n" "$*" >> "$RUAB_ROOT/tmp/route_check.log"\n', newline="\n")
        route_check.chmod(0o755)
        conf = self.root / "etc/ruantiblock/ruantiblock.conf"
        conf.write_text(conf.read_text() + "PROXY_MODE=2\nVPN_ROUTE_CHECK=1\n", newline="\n")

        started = self.run_cli("start")
        self.assertEqual(started.returncode, 0, started.stderr)
        self.assertIn("route_check start", self.log("route_check.log"))

        updated = self.run_cli("update")
        self.assertEqual(updated.returncode, 0, updated.stderr)

    def test_start_batches_nft_setup_atomically_with_performance_policy(self):
        conf = self.root / "etc/ruantiblock/ruantiblock.conf"
        conf.write_text(
            conf.read_text() + "PROXY_MODE=3\nT_PROXY_TYPE=1\nT_PROXY_PORT_TCP=1100\n",
            newline="\n",
        )
        (self.root / "tmp/nft_running").unlink(missing_ok=True)

        started = self.run_cli("start")

        self.assertEqual(started.returncode, 0, started.stderr)
        # No per-rule `nft add ...` forks during start; all batched into one `nft -f` file
        nft_lines = self.log("nft.log").splitlines()
        self.assertFalse(any(line.startswith("nft add ") for line in nft_lines), nft_lines)
        applied = self.log("applied")
        self.assertIn("add table ip r", applied)
        self.assertIn("policy performance;", applied)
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
        conf = self.root / "etc/ruantiblock/ruantiblock.conf"
        conf.write_text(
            conf.read_text() + "PROXY_MODE=3\nT_PROXY_TYPE=1\nT_PROXY_PORT_TCP=1100\n",
            newline="\n",
        )

        reloaded = self.run_cli("reload-routes")

        self.assertEqual(reloaded.returncode, 0, reloaded.stderr)
        self.assertNotIn("delete chain", self.log("nft.log"))
        self.assertIn("ip rule add fwmark 8 table 201 priority 1000", self.log("ip.log"))
        self.assertIn("ip route add local default dev lo table 201", self.log("ip.log"))


if __name__ == "__main__":
    unittest.main()
