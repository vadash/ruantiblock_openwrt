import os
import re
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
CUSTOM_CRON = "0 3 */3 * * /usr/bin/ruantiblock update\n15 4 * * * /usr/bin/other update\n"
PACKAGE_MAKEFILES = (
    "ruantiblock/Makefile",
    "luci-app-ruantiblock/Makefile",
)


class PackageHookTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.prefix = Path(self.temp.name)
        for directory in ("usr/bin", "etc/init.d", "etc/crontabs", "tmp"):
            (self.prefix / directory).mkdir(parents=True, exist_ok=True)

        self._write_executable(
            "usr/bin/ruantiblock",
            """#!/bin/sh
printf 'main:%s\\n' "$1" >> "$PREFIX/tmp/calls"
case "$1" in
    raw-status)
        cat "$PREFIX/tmp/running" 2>/dev/null || printf '2'
        ;;
    destroy)
        printf '0' > "$PREFIX/tmp/running"
        ;;
esac
""",
        )
        self._write_executable(
            "etc/init.d/ruantiblock",
            """#!/bin/sh
printf 'init:%s\\n' "$1" >> "$PREFIX/tmp/calls"
case "$1" in
    enabled)
        test "$(cat "$PREFIX/tmp/enabled" 2>/dev/null)" = 1
        ;;
    enable)
        printf '1' > "$PREFIX/tmp/enabled"
        ;;
    disable)
        printf '0' > "$PREFIX/tmp/enabled"
        ;;
    start)
        printf '1' > "$PREFIX/tmp/running"
        ;;
esac
""",
        )
        self._write_executable(
            "etc/init.d/cron",
            """#!/bin/sh
printf 'cron:%s\\n' "$1" >> "$PREFIX/tmp/calls"
""",
        )
        (self.prefix / "etc/crontabs/root").write_text(CUSTOM_CRON)
        (self.prefix / "tmp/enabled").write_text("1")
        (self.prefix / "tmp/running").write_text("0")

    def _write_executable(self, relative_path, content):
        path = self.prefix / relative_path
        path.write_text(content)
        path.chmod(0o755)

    def _hook(self, name):
        makefile = (ROOT / "ruantiblock/Makefile").read_text()
        match = re.search(
            rf"^define Package/\$\(PKG_NAME\)/{name}\n(.*?)^endef$",
            makefile,
            re.MULTILINE | re.DOTALL,
        )
        self.assertIsNotNone(match, f"missing {name} maintainer hook")
        body = match.group(1).replace("$$", "$")
        for name in ("ruab_migrate", "ruab_ipv4.awk"):
            source = f"files/usr/libexec/ruantiblock/{name}"
            body = body.replace(f"$(file <./{source})", (ROOT / "ruantiblock" / source).read_text())
        script = self.prefix / "tmp" / name
        script.write_text(body)
        script.chmod(0o755)
        if 'PREFIX="${PREFIX:-}"' not in body:
            self.fail(f"{name} must support PREFIX for isolated execution")
        return script

    def _run(self, hook, action, *args):
        environment = os.environ.copy()
        prefix = self.prefix.as_posix()
        environment["PREFIX"] = f"/{prefix[0].lower()}{prefix[2:]}" if os.name == "nt" else prefix
        script = self._hook(hook)
        if hook == "preinst":
            command = ["sh", str(script), action, *args]
        else:
            command = ["sh", "-c", '. "$0"', str(script), f"/usr/lib/opkg/info/ruantiblock.{hook}", action, *args]
        subprocess.run(
            command,
            check=True,
            capture_output=True,
            text=True,
            env=environment,
        )

    def _calls(self):
        path = self.prefix / "tmp/calls"
        return path.read_text() if path.exists() else ""

    def _upgrade(self):
        self._run("prerm", "upgrade")
        self._run("preinst", "upgrade", "3.0.0-r1")
        self._run("postinst", "configure")

    def test_upgrade_preserves_enabled_running_service_and_custom_cron(self):
        self._upgrade()

        self.assertEqual((self.prefix / "tmp/enabled").read_text(), "1")
        self.assertEqual((self.prefix / "tmp/running").read_text(), "1")
        self.assertEqual((self.prefix / "etc/crontabs/root").read_text(), CUSTOM_CRON)
        self.assertNotIn("init:disable", self._calls())
        self.assertNotIn("cron:restart", self._calls())

    def test_upgrade_preserves_disabled_stopped_service(self):
        (self.prefix / "tmp/enabled").write_text("0")
        (self.prefix / "tmp/running").write_text("2")

        self._upgrade()

        self.assertEqual((self.prefix / "tmp/enabled").read_text(), "0")
        self.assertEqual((self.prefix / "tmp/running").read_text(), "0")
        self.assertNotIn("init:enable\n", self._calls())
        self.assertNotIn("init:start\n", self._calls())

    def test_rejected_upgrade_never_stops_service_or_requires_new_binaries(self):
        config = self.prefix / "etc/config/ruantiblock"
        config.parent.mkdir()
        config.write_text("config main 'config'\n option proxy_mode '2'\n")
        with self.assertRaises(subprocess.CalledProcessError):
            self._run("preinst", "upgrade")
        self.assertNotIn("main:destroy", self._calls())
        self.assertFalse((self.prefix / "tmp/ruantiblock.opkg-state").exists())
        self.assertIn("proxy_mode '2'", config.read_text())

    def test_rejected_v2_upgrade_restarts_service_stopped_by_old_prerm(self):
        config = self.prefix / "etc/config/ruantiblock"
        config.parent.mkdir()
        config.write_text("config main 'config'\n option proxy_mode '2'\n")
        (self.prefix / "tmp/running").write_text("2")
        with self.assertRaises(subprocess.CalledProcessError):
            self._run("preinst", "upgrade", "2.3.0-r1")
        self.assertIn("init:start", self._calls())
        self.assertNotIn("main:destroy", self._calls())

    def test_upgrade_stages_inputs_before_installing_new_helper(self):
        config = self.prefix / "etc/config/ruantiblock"
        config.parent.mkdir()
        config.write_text("config main 'config'\n option proxy_mode '3'\n option t_proxy_type '1'\n"
                          "config user_instance 'work'\n option u_enabled '1'\n option u_proxy_mode '3'\n"
                          " option u_t_proxy_type '1'\n list u_entries_remote 'https://lists.example/work'\n")
        old = self.prefix / "etc/ruantiblock/user_lists/work"
        old.parent.mkdir(parents=True)
        old.write_text("old.example\n")
        (self.prefix / "tmp/running").write_text("2")
        self._run("preinst", "upgrade", "2.3.0-r1")
        old.unlink()
        helper = "usr/libexec/ruantiblock/ruab_migrate"
        (self.prefix / helper).parent.mkdir(parents=True)
        self._write_executable(helper, (ROOT / "ruantiblock/files" / helper).read_text())
        self._run("postinst", "configure")
        self.assertEqual((self.prefix / "etc/ruantiblock/user_entries").read_text(), "old.example\n")
        self.assertIn("list entries_remote 'https://lists.example/work'", config.read_text())
        self.assertIn("init:start", self._calls())

    def test_subsequent_upgrade_does_not_destroy_the_verified_cache(self):
        config = self.prefix / "etc/config/ruantiblock"
        config.parent.mkdir()
        config.write_text("config main 'config'\n option schema_version '3'\n")
        self._upgrade()
        self.assertNotIn("main:destroy", self._calls())
        self.assertIn("main:stop", self._calls())
        self.assertIn("init:start", self._calls())

    def test_upgrade_restarts_busy_service(self):
        (self.prefix / "tmp/running").write_text("3")

        self._upgrade()

        self.assertEqual((self.prefix / "tmp/running").read_text(), "1")

    def test_fresh_install_does_not_change_service_or_cron(self):
        (self.prefix / "tmp/enabled").write_text("0")
        (self.prefix / "tmp/ruantiblock.opkg-state").write_text("1\n1\n")

        self._run("preinst", "install")
        self._run("postinst", "configure")

        self.assertEqual((self.prefix / "tmp/enabled").read_text(), "0")
        self.assertEqual((self.prefix / "tmp/running").read_text(), "0")
        self.assertEqual((self.prefix / "etc/crontabs/root").read_text(), CUSTOM_CRON)
        self.assertFalse((self.prefix / "tmp/ruantiblock.opkg-state").exists())
        self.assertNotIn("init:enable", self._calls())
        self.assertNotIn("init:start", self._calls())

    def test_removal_cleans_service_and_only_ruantiblock_cron(self):
        self._run("prerm", "remove")

        self.assertEqual((self.prefix / "tmp/enabled").read_text(), "0")
        self.assertEqual((self.prefix / "tmp/running").read_text(), "0")
        self.assertEqual(
            (self.prefix / "etc/crontabs/root").read_text(),
            "15 4 * * * /usr/bin/other update\n",
        )
        self.assertIn("init:disable", self._calls())
        self.assertIn("cron:restart", self._calls())

    def test_removal_without_crontab_succeeds(self):
        (self.prefix / "etc/crontabs/root").unlink()

        self._run("prerm", "remove")

        self.assertIn("cron:restart", self._calls())


class PackageVersionTests(unittest.TestCase):
    def test_all_feed_packages_use_first_release_versions(self):
        for relative_path in PACKAGE_MAKEFILES:
            with self.subTest(makefile=relative_path):
                content = (ROOT / relative_path).read_text()
                version = re.search(r"^PKG_VERSION:=(.+)$", content, re.MULTILINE)
                release = re.search(r"^PKG_RELEASE:=(.+)$", content, re.MULTILINE)
                self.assertIsNotNone(version)
                self.assertIsNotNone(release)
                self.assertEqual(version.group(1), "3.0.0")
                self.assertEqual(release.group(1), "1")

    def test_release_validation_requires_matching_core_and_luci_versions(self):
        workflow = (ROOT / ".github/workflows/build-packages.yml").read_text()
        step = re.search(
            r"- name: Validate release versions\n.*?run: \|\n(.*?)(?=\n      - name:)",
            workflow,
            re.DOTALL,
        )
        self.assertIsNotNone(step)
        commands = textwrap.dedent(step.group(1))
        environment = os.environ.copy()
        environment.update(GITHUB_REF_TYPE="branch", GITHUB_REF_NAME="main")
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            for relative_path in PACKAGE_MAKEFILES:
                makefile = directory / relative_path
                makefile.parent.mkdir(parents=True, exist_ok=True)
                version = "3.0.1" if relative_path == "luci-app-ruantiblock/Makefile" else "3.0.0"
                makefile.write_text(f"PKG_VERSION:={version}\nPKG_RELEASE:=1\n")
            mismatched = subprocess.run(
                ["bash", "-e", "-o", "pipefail", "-c", commands],
                cwd=directory,
                env=environment,
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(mismatched.returncode, 0)
            for relative_path in PACKAGE_MAKEFILES:
                (directory / relative_path).write_text("PKG_VERSION:=3.0.0\nPKG_RELEASE:=1\n")
            matching = subprocess.run(
                ["bash", "-e", "-o", "pipefail", "-c", commands],
                cwd=directory,
                env=environment,
                capture_output=True,
                text=True,
            )
            self.assertEqual(matching.returncode, 0, matching.stderr)


    def test_translation_version_matches_feed_release(self):
        content = (ROOT / "luci-app-ruantiblock/Makefile").read_text()
        po_version = re.search(r"^PKG_PO_VERSION:=(.+)$", content, re.MULTILINE)
        self.assertIsNotNone(po_version)
        self.assertEqual(po_version.group(1), "$(PKG_VERSION)-r$(PKG_RELEASE)")


if __name__ == "__main__":
    unittest.main()
