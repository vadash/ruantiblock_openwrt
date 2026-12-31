import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


HELPERS = Path(__file__).resolve().parents[1] / 'ruantiblock/files/usr/libexec/ruantiblock'


class MigrationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        prefix = self.root.as_posix()
        if os.name == 'nt':
            prefix = f'/{prefix[0].lower()}{prefix[2:]}'
        self.env = dict(os.environ, RUAB_ROOT=prefix)
        self.config = self.root / 'etc/config/ruantiblock'
        self.inputs = self.root / 'etc/ruantiblock'
        self.backup = self.root / 'etc/ruantiblock-backup-v2'
        self.data = self.root / 'var/ruantiblock'
        self.dns = self.root / 'var/dnsmasq.d'
        self.helpers = self.root / 'usr/libexec/ruantiblock'
        self.archive = self.inputs / 'cache/lists.tar.gz'
        for folder in (self.root / 'tmp', self.config.parent, self.inputs / 'user_lists', self.data, self.dns, self.helpers):
            folder.mkdir(parents=True)
        for name in ('ruab_list_cache', 'ruab_migrate', 'ruab_ipv4.awk'):
            shutil.copy(HELPERS / name, self.helpers / name)
        config = """config main 'config'
 option proxy_mode '3'
 option t_proxy_type '1'
 option t_proxy_port_tcp '1100'
 option t_proxy_port_udp '1100'
 option allowed_hosts_mode '2'
 list allowed_hosts_list '192.168.1.105'
 option enable_fproxy '1'
 list fproxy_list '192.168.1.120'
 option bypass_mode '1'
 option bllist_preset 'ruantiblock-fqdn'
"""
        self.urls = [f'https://lists.example/{i}?a=1&b=2' for i in range(8)]
        self.entries = []
        status, nft, dns = [], [], []
        for n, name in enumerate(('list1', 'custom', 'list3'), start=1):
            config += f"""config user_instance '{name}'
 option u_enabled '1'
 option u_proxy_mode '3'
 option u_t_proxy_type '1'
 option u_t_proxy_port_tcp '1100'
 option u_enable_entries_remote_proxy '1'
"""
            self.entries.append(f'{name}.example')
            (self.inputs / 'user_lists' / name).write_text(self.entries[-1])
            status.append(f'0 0 1 {name}:local')
            dns.append(f'nftset=/{name}.example/4#ip#r#d.{name}')
            for url in self.urls[3*n-3:3*n]:
                config += f" list u_entries_remote '{url}'\n"
                status.append(f'1 1 0 {name}:{url}')
            nft.extend((f'flush set ip r c.{name}', f'flush set ip r i.{name}', 'table ip r {',
                        f'set c.{name} {{type ipv4_addr;size 65535;policy performance;flags interval;auto-merge;elements={{198.51.{n}.0/24,}};}}',
                        f'set i.{name} {{type ipv4_addr;size 1000000;policy performance;flags dynamic;elements={{203.0.113.{n},}};}}', '}' ))
        config += "config user_instance 'off'\n option u_enabled '0'\n option u_proxy_mode '2'\n list u_entries_remote 'https://disabled.example/'\n"
        self.config.write_text(config)
        self.config.chmod(0o600)
        (self.inputs / 'user_lists/off').write_text('disabled.example\n')
        (self.inputs / 'bypass_entries').write_text('direct.example\n')
        (self.data / 'update_status').write_text('0 0 1 01.02.2025-03:04\n')
        (self.data / 'user_entries_status').write_text('\n'.join(status) + '\n')
        (self.data / 'ruantiblock.ip').write_text('flush set ip r c\nflush set ip r i\n')
        (self.data / 'ruantiblock_bypass.ip').write_text('flush set ip r bi\nflush set ip r bd\n')
        (self.data / 'ruantiblock_user_instances.ip').write_text('\n'.join(nft) + '\n')
        (self.dns / '00-ruantiblock_bypass.dnsmasq').write_text('nftset=/direct.example/4#ip#r#bd\n')
        (self.dns / '01-ruantiblock_user_instances.dnsmasq').write_text('\n'.join(dns) + '\n')
        (self.dns / '02-ruantiblock.dnsmasq').write_text('nftset=/main.example/4#ip#r#d\n')

    def command(self, *args, success=True):
        result = subprocess.run(['sh', str(self.helpers / args[0]), *args[1:]], env=self.env, capture_output=True, text=True)
        if success:
            self.assertEqual(result.returncode, 0, result.stderr)
        else:
            self.assertNotEqual(result.returncode, 0, result.stdout)
        return result

    def test_upgrade_converts_verified_snapshot_after_old_files_disappear(self):
        old = self.config.read_bytes()
        self.command('ruab_list_cache', 'save')
        original = self.archive.read_bytes()
        shutil.rmtree(self.data)
        shutil.rmtree(self.dns)
        self.command('ruab_migrate', 'prepare')
        self.assertEqual(self.config.read_bytes(), old)
        self.assertEqual((self.backup / 'config').read_bytes(), old)
        self.assertEqual((self.backup / 'ruantiblock/cache/lists.tar.gz').read_bytes(), original)
        shutil.rmtree(self.inputs / 'user_lists')
        (self.helpers / 'ruab_parser_user_entries').write_text('#!/bin/sh\nexit 1\n')
        self.command('ruab_migrate', 'commit')
        config = self.config.read_text()
        self.assertNotIn('user_instance', config)
        self.assertIn("option schema_version '3'", config)
        self.assertIn("option enable_direct '1'", config)
        self.assertIn("list direct_list '192.168.1.105'", config)
        self.assertIn("list fproxy_list '192.168.1.120'", config)
        self.assertIn("option enable_entries_remote_proxy '1'", config)
        self.assertEqual([line.strip() for line in config.splitlines() if 'list entries_remote' in line],
                         [f"list entries_remote '{url}'" for url in self.urls])
        self.assertEqual((self.inputs / 'user_entries').read_text().splitlines(), self.entries)
        if os.name != 'nt':
            self.assertEqual(self.config.stat().st_mode & 0o777, 0o600)
        self.command('ruab_migrate')
        self.assertEqual(self.config.read_text(), config)
        (self.backup / 'ruantiblock/user_lists/list1').write_text('independent backup\n')
        self.command('ruab_list_cache', 'restore')
        nft = (self.data / 'ruantiblock_user_instances.ip').read_text()
        self.assertNotIn('c.list1', nft)
        self.assertIn('ip r uc', nft)
        self.assertIn('ip r ui', nft)
        for n in range(1, 4):
            self.assertIn(f'198.51.{n}.0/24', nft)
            self.assertIn(f'203.0.113.{n}', nft)
        dns = (self.dns / '01-ruantiblock_user_instances.dnsmasq').read_text()
        self.assertEqual(dns.splitlines(), [f'nftset=/{host}/4#ip#r#d' for host in self.entries])
        status = (self.data / 'user_entries_status').read_text().splitlines()
        self.assertIn('0 0 3 local', status)
        self.assertEqual([line.split()[3] for line in status if 'https:' in line], self.urls)
        self.assertEqual((self.data / 'update_status').read_text(), '0 0 1 01.02.2025-03:04\n')
        self.assertEqual((self.dns / '00-ruantiblock_bypass.dnsmasq').read_text(), 'nftset=/direct.example/4#ip#r#bd\n')

    def test_unwritable_snapshot_preserves_original_config_and_can_retry(self):
        old = self.config.read_bytes()
        self.command('ruab_migrate', 'prepare')
        self.archive.mkdir(parents=True)
        self.command('ruab_migrate', 'commit', success=False)
        self.assertEqual(self.config.read_bytes(), old)
        self.assertFalse((self.inputs / 'user_entries').exists())
        self.archive.rmdir()
        self.command('ruab_migrate', 'commit')
        self.assertTrue(self.archive.is_file())
        self.command('ruab_list_cache', 'restore')

    def test_unverified_live_payload_older_than_its_inputs_is_not_relabelled(self):
        old = self.config.read_bytes()
        os.utime(self.data / 'ruantiblock_user_instances.ip', (10, 10))
        self.command('ruab_migrate', success=False)
        self.assertEqual(self.config.read_bytes(), old)
        self.assertFalse(self.archive.exists())

    def test_incompatible_legacy_policy_never_publishes_a_partial_config(self):
        original = self.config.read_text()
        for current, replacement in (("proxy_mode '3'", "proxy_mode '1'"), ("t_proxy_type '1'", "t_proxy_type '0'"),
                                     ("allowed_hosts_mode '2'", "allowed_hosts_mode '1'"),
                                     ("u_t_proxy_port_tcp '1100'", "u_t_proxy_port_tcp '1200'"),
                                     ('ruantiblock-fqdn', 'zapret-info-ip'), ('192.168.1.120', '192.168.1.105')):
            with self.subTest(replacement=replacement):
                text = original.replace(current, replacement, 1)
                self.config.write_text(text)
                self.command('ruab_migrate', success=False)
                self.assertEqual(self.config.read_text(), text)
                self.assertFalse((self.inputs / 'user_entries').exists())

    def test_legacy_uci_values_are_never_evaluated(self):
        self.config.write_text(self.config.read_text().replace(self.urls[0], 'https://example/$(touch "$RUAB_ROOT/tmp/evaluated")'))
        self.command('ruab_migrate', success=False)
        self.assertFalse((self.root / 'tmp/evaluated').exists())

    def test_stale_or_corrupt_snapshot_cannot_get_a_new_fingerprint(self):
        self.command('ruab_list_cache', 'save')
        original = self.config.read_text()
        (self.inputs / 'user_lists/list1').write_text('changed.example\n')
        for content in (self.archive.read_bytes(), b'broken gzip'):
            self.archive.write_bytes(content)
            self.command('ruab_migrate', success=False)
            self.assertEqual(self.config.read_text(), original)
            self.assertEqual(self.archive.read_bytes(), content)


if __name__ == '__main__':
    unittest.main()
