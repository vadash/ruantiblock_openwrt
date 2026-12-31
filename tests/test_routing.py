import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


NFT_FUNCTIONS = Path(__file__).resolve().parents[1] / 'ruantiblock/files/usr/share/ruantiblock/nft_functions'


class RoutingTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        shutil.copyfile(NFT_FUNCTIONS, self.root / 'nft_functions')

    def shell(self, command, **options):
        setup = '''
        RUAB_ROOT=$PWD
        NFT_CMD=nft_capture IP_CMD=ip_capture NFT_TABLE='ip r'
        DNSMASQ_SETS_CACHE_FILE=$PWD/cache/addresses
        IP_DATA_FILE=main IP_DATA_FILE_USER_INSTANCES=user IP_DATA_FILE_BYPASS=bypass
        IP_DATA_FILE_TMP=main.tmp IP_DATA_FILE_USER_INSTANCES_TMP=user.tmp IP_DATA_FILE_BYPASS_TMP=bypass.tmp
        nft_capture() {
            case "$1" in
                -f) echo BEGIN; cat "$2"; echo END; return "${NFT_FAILURE:-0}" ;;
                -n) cat "$RUAB_ROOT/$6" ;;
                *) echo "nft $*" ;;
            esac
        }
        ip_capture() {
            echo "ip $*" >> routes
            if [ "$*" = '-4 addr list' ]; then
                echo '    inet 198.51.100.9/29 scope global eth0'
            fi
        }
        MakeLogRecord() { echo "$*" >&2; }
        date() { echo 1800000000; }
        . ./nft_functions
        '''
        env = dict(os.environ, TIMEOUT_HOURS='24', T_PROXY_PORT='1100', PROXY_LOCAL_CLIENTS='0',
                   T_PROXY_ALLOW_UDP='0', REJECT_QUIC='1', ENABLE_DIRECT='1', DIRECT_LIST='192.168.1.105',
                   ENABLE_FPROXY='1', FPROXY_LIST='192.168.1.120', BYPASS_MODE='1')
        env.update(options)
        return subprocess.run([shutil.which('sh'), '-c', setup + command], cwd=self.root,
                              env=env, capture_output=True, text=True)

    def policy(self, **options):
        result = self.shell('SetNetConfig', **options)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def test_direct_and_bypass_win_over_device_and_normal_rules(self):
        rules = self.policy()
        self.assertIn('direct { 192.168.1.105 }', rules)
        self.assertIn('fproxy { 192.168.1.120 }', rules)
        self.assertIn('198.51.100.9/29', rules)
        self.assertIn('192.168.0.0/16', rules)
        for chain in ('blacklist', 'quic'):
            body = '\n'.join(line for line in rules.splitlines() if f'rule ip r {chain} ' in line)
            matches = ['meta mark 255', '@local_ip', '@direct', '@bi', '@bd', '@fproxy', '@d ', '@c ', '@i ', '@uc ', '@ui ']
            positions = [body.index(match) for match in matches]
            self.assertEqual(positions, sorted(positions))
        self.assertIn('meta l4proto tcp tproxy to :1100', rules)
        self.assertNotIn('meta l4proto udp tproxy', rules)
        self.assertIn('hook forward', rules)
        self.assertIn('udp dport 443 jump quic', rules)
        self.assertIn('reject with icmp type port-unreachable', rules)
        self.assertIn('iifname "lo" meta mark 8 goto deliver', rules)
        self.assertIn('iifname != "br-lan" iifname != "br-lan.*" return', rules)
        self.assertIn('ip daddr @bllist_proxy', rules)
        self.assertNotIn('output_route jump blacklist', rules)
        routes = (self.root / 'routes').read_text()
        self.assertIn('rule add priority 1000 fwmark 8 table 201', routes)
        self.assertIn('route replace local default dev lo table 201', routes)

    def test_router_and_udp_are_independent_of_device_switches(self):
        rules = self.policy(PROXY_LOCAL_CLIENTS='1', T_PROXY_ALLOW_UDP='1', T_PROXY_PORT='1234',
                            ENABLE_DIRECT='0', ENABLE_FPROXY='0', BYPASS_MODE='0')
        self.assertIn('output_route jump blacklist', rules)
        self.assertIn('output_quic udp dport 443 jump quic', rules)
        self.assertIn('udp dport != 443 meta mark set 8', rules)
        self.assertIn('meta l4proto udp tproxy to :1234', rules)
        self.assertNotIn('192.168.1.105', rules)
        self.assertNotIn('192.168.1.120', rules)
        self.assertNotIn('@bd', rules)
        rules = self.policy(T_PROXY_ALLOW_UDP='1', REJECT_QUIC='0')
        self.assertIn('meta l4proto udp meta mark set 8', rules)
        self.assertNotIn('reject', rules)

    def test_failed_install_removes_policy_route(self):
        result = self.shell('SetNetConfig', NFT_FAILURE='1')
        self.assertNotEqual(result.returncode, 0)
        routes = (self.root / 'routes').read_text()
        self.assertIn('rule del priority 1000 fwmark 8 table 201', routes.split('rule add')[-1])
        self.assertIn('route del local default dev lo table 201', routes)

    def test_staged_replacement_is_one_static_only_transaction(self):
        for name, data in [('main', ''), ('user', 'add element ip r ui { 8.8.8.8 }'),
                           ('bypass', 'add element ip r bi { 9.9.9.0/24 }')]:
            (self.root / f'{name}.tmp').write_text(data)
            (self.root / name).write_text('old')
        result = self.shell('UpdateBllistSets staged', NFT_FAILURE='1')
        self.assertNotEqual(result.returncode, 0)
        lines = result.stdout.splitlines()
        self.assertEqual(lines.count('BEGIN'), 1)
        self.assertEqual({line.split()[-1] for line in lines if line.startswith('flush set ')},
                         {'c', 'i', 'uc', 'ui', 'bi'})
        self.assertIn('add element ip r ui { 8.8.8.8 }', lines)
        self.assertIn('add element ip r bi { 9.9.9.0/24 }', lines)
        self.assertNotIn('old', result.stdout)
        (self.root / 'main.tmp').unlink()
        result = self.shell('UpdateBllistSets staged')
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn('BEGIN', result.stdout)

    def test_save_and_restore_preserve_age_and_skip_stale_addresses(self):
        rules = self.policy()
        for name in ('d', 'bd'):
            self.assertIn(f'ct state new ip daddr @{name} update @{name} {{ ip daddr timeout 24h }}', rules)
        (self.root / 'd').write_text('set d {\n elements = { 8.8.8.8 expires 23h59m10s555ms,\n'
                                     ' 1.1.1.1 expires 220ms }\n}\n')
        (self.root / 'bd').write_text('set bd {\n elements = { 4.4.4.4 timeout 1d expires 15m }\n}\n')
        result = self.shell('SaveDynamicNftSets')
        self.assertEqual(result.returncode, 0, result.stderr)
        cache = self.root / 'cache/addresses'
        with cache.open('a') as stream:
            stream.write('d 3.3.3.3 1799913599\n')
            stream.write('delete table ip r\n')
        result = self.shell('RestoreDynamicNftSets')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('d { 8.8.8.8 timeout 24h expires 86350s', result.stdout)
        self.assertIn('bd { 4.4.4.4 timeout 24h expires 900s', result.stdout)
        self.assertNotIn('1.1.1.1', result.stdout)
        self.assertNotIn('3.3.3.3', result.stdout)
        self.assertNotIn('delete table', result.stdout)
