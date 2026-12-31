import hashlib
import http.server
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import textwrap
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SDK_NAME = "openwrt-sdk-24.10.0-rockchip-armv8_gcc-13.3.0_musl.Linux-x86_64.tar.zst"
SDK_HASH = "f61047b0edf02049d0a4c9df3192e682505d5f5e1fed33a3641db80f60232d18"
ARIA2 = os.environ.get("ARIA2_BIN") or shutil.which("aria2c")


class WorkflowTests(unittest.TestCase):
    def sdk_step(self, name):
        workflow = (ROOT / ".github/workflows/build-packages.yml").read_text()
        step = re.search(
            rf"- name: {re.escape(name)}\n.*?run: \|\n(.*?)(?=\n      - name:)",
            workflow, re.DOTALL,
        )
        self.assertIsNotNone(step)
        return textwrap.dedent(step.group(1))

    def run_download(self, directory, contents=b"sdk fixture", failure=False):
        binary = directory / "bin"
        binary.mkdir(exist_ok=True)
        client = binary / "aria2c"
        client.write_text("""#!/bin/sh
printf 'called\\n' >> download.calls
for option do
    case "$option" in --out=*) output=${option#--out=} ;; esac
done
cp fixture "sdk-cache/$output"
[ "$DOWNLOAD_FAILURE" != 1 ] || exit 2
""")
        client.chmod(0o755)
        (directory / "fixture").write_bytes(contents)
        env = dict(os.environ, SDK_FILE=SDK_NAME,
                   SDK_HASH=hashlib.sha256(contents).hexdigest(),
                   SDK_BASE_URL="https://example.invalid", DOWNLOAD_FAILURE=str(int(failure)))
        script = 'PATH="$PWD/bin:$PATH"\n' + self.sdk_step("Download and verify OpenWrt SDK")
        return subprocess.run(["bash", "-e", "-o", "pipefail", "-c", script],
                              cwd=directory, env=env, capture_output=True, text=True, timeout=10)

    def run_real_client(self, directory, env, script=None):
        binary = directory / "bin"
        binary.mkdir()
        wrapper = binary / "aria2c"
        wrapper.write_text('#!/bin/sh\nexec "$ARIA2_BIN" "$@"\n')
        wrapper.chmod(0o755)
        env["ARIA2_BIN"] = Path(ARIA2).as_posix()
        script = 'PATH="$PWD/bin:$PATH"\n' + (script or self.sdk_step("Download and verify OpenWrt SDK"))
        return subprocess.run(["bash", "-e", "-o", "pipefail", "-c", script],
                              cwd=directory, env=env, capture_output=True, text=True, timeout=10)

    def test_download_miss_verifies_then_reuses_archive_without_network(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            first = self.run_download(directory)
            self.assertEqual(first.returncode, 0, first.stderr)
            archive = directory / "sdk-cache" / SDK_NAME
            self.assertEqual(archive.read_bytes(), b"sdk fixture")
            self.assertIn("Downloading", first.stdout)
            second = self.run_download(directory, failure=True)
            self.assertEqual(second.returncode, 0, second.stderr)
            self.assertIn("Using cached", second.stdout)
            self.assertEqual((directory / "download.calls").read_text(), "called\n")
            self.assertFalse(archive.with_suffix(archive.suffix + ".part").exists())

    def test_corrupt_cached_archive_fails_verification(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            cache = directory / "sdk-cache"
            cache.mkdir()
            (cache / SDK_NAME).write_bytes(b"corrupt")
            result = self.run_download(directory)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("FAILED", result.stdout)
            self.assertFalse((directory / "download.calls").exists())

    def test_failed_download_does_not_publish_partial_archive(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            result = self.run_download(directory, failure=True)
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertFalse((directory / "sdk-cache" / SDK_NAME).exists())
            self.assertNotIn("Verifying", result.stdout)

    @unittest.skipUnless(ARIA2, "aria2c required for network transfer tests")
    def test_transient_http_failure_is_retried_with_real_client(self):
        contents = b"sdk fixture"
        attempts = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                attempts.append(self.path)
                body = b"" if len(attempts) == 1 else contents
                self.send_response(503 if len(attempts) == 1 else 200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with tempfile.TemporaryDirectory() as temp:
                env = dict(os.environ, SDK_FILE=SDK_NAME,
                           SDK_HASH=hashlib.sha256(contents).hexdigest(),
                           SDK_BASE_URL=f"http://127.0.0.1:{server.server_port}",
                           NO_PROXY="127.0.0.1")
                result = self.run_real_client(Path(temp), env)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(len(attempts), 2)
                self.assertEqual((Path(temp) / "sdk-cache" / SDK_NAME).read_bytes(), contents)
        finally:
            server.shutdown()
            server.server_close()
            thread.join()

    @unittest.skipUnless(ARIA2, "aria2c required for network transfer tests")
    def test_stalled_body_times_out_without_publishing_archive(self):
        release = threading.Event()

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Length", "209000000")
                self.end_headers()
                release.wait(5)

            def log_message(self, *args):
                pass

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with tempfile.TemporaryDirectory() as temp:
                env = dict(os.environ, SDK_FILE=SDK_NAME, SDK_HASH=SDK_HASH,
                           SDK_BASE_URL=f"http://127.0.0.1:{server.server_port}",
                           NO_PROXY="127.0.0.1")
                # Scale the waiting limits, not the transfer-failure behavior.
                script = self.sdk_step("Download and verify OpenWrt SDK")
                script = script.replace("--timeout=20", "--timeout=1")
                script = script.replace("--max-tries=3", "--max-tries=1")
                result = self.run_real_client(Path(temp), env, script)
                self.assertNotEqual(result.returncode, 0, result.stderr + result.stdout)
                self.assertFalse((Path(temp) / "sdk-cache" / SDK_NAME).exists())
                self.assertNotIn("Verifying", result.stdout)
        finally:
            release.set()
            server.shutdown()
            server.server_close()
            thread.join()

    @unittest.skipUnless(ARIA2, "aria2c required for network transfer tests")
    def test_segmented_transfer_assembles_the_complete_verified_archive(self):
        contents = bytes(range(256)) * 32768
        ranges = []
        ready = threading.Event()

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                start, end = 0, len(contents) - 1
                range_header = self.headers.get("Range")
                if range_header:
                    ranges.append(range_header)
                    interval = re.fullmatch(r"bytes=(\d+)-(\d*)", range_header)
                    start = int(interval[1])
                    if interval[2]:
                        end = min(int(interval[2]), end)
                    self.send_response(206)
                    self.send_header("Content-Range", f"bytes {start}-{end}/{len(contents)}")
                else:
                    self.send_response(200)
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Length", str(end - start + 1))
                self.end_headers()
                if range_header:
                    ready.set()
                else:
                    ready.wait(1)
                try:
                    for offset in range(start, end + 1, 65536):
                        self.wfile.write(contents[offset:min(offset + 65536, end + 1)])
                        self.wfile.flush()
                        time.sleep(0.002)
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                    pass

            def log_message(self, *args):
                pass

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with tempfile.TemporaryDirectory() as temp:
                env = dict(os.environ, SDK_FILE=SDK_NAME,
                           SDK_HASH=hashlib.sha256(contents).hexdigest(),
                           SDK_BASE_URL=f"http://127.0.0.1:{server.server_port}",
                           NO_PROXY="127.0.0.1")
                script = self.sdk_step("Download and verify OpenWrt SDK").replace(
                    "--min-split-size=8M", "--min-split-size=1M")
                result = self.run_real_client(Path(temp), env, script)
                self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
                self.assertTrue(ranges, "Server never received a ranged request")
                self.assertEqual((Path(temp) / "sdk-cache" / SDK_NAME).read_bytes(), contents)
        finally:
            ready.set()
            server.shutdown()
            server.server_close()
            thread.join()

    @unittest.skipUnless(ARIA2, "aria2c required for network transfer tests")
    def test_failed_primary_uses_mirror_and_verifies_the_same_archive(self):
        contents = b"sdk fixture"
        requests = []

        class Primary(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                requests.append("primary")
                self.send_response(503)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, *args):
                pass

        class Mirror(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                requests.append("mirror")
                self.send_response(200)
                self.send_header("Content-Length", str(len(contents)))
                self.end_headers()
                self.wfile.write(contents)

            def log_message(self, *args):
                pass

        servers = [http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
                   for handler in (Primary, Mirror)]
        threads = [threading.Thread(target=s.serve_forever, daemon=True) for s in servers]
        for thread in threads:
            thread.start()
        try:
            with tempfile.TemporaryDirectory() as temp:
                env = dict(os.environ, SDK_FILE=SDK_NAME,
                           SDK_HASH=hashlib.sha256(contents).hexdigest(),
                           SDK_BASE_URL=f"http://127.0.0.1:{servers[0].server_port}",
                           SDK_MIRROR_URL=f"http://127.0.0.1:{servers[1].server_port}",
                           NO_PROXY="127.0.0.1")
                result = self.run_real_client(Path(temp), env)
                self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
                self.assertEqual(requests[0], "primary")
                self.assertIn("mirror", requests)
                self.assertEqual((Path(temp) / "sdk-cache" / SDK_NAME).read_bytes(), contents)
        finally:
            for server in servers:
                server.shutdown()
                server.server_close()
            for thread in threads:
                thread.join()

    def test_sdk_metadata_parser_handles_binary_marker(self):
        workflow = (ROOT / ".github/workflows/build-packages.yml").read_text()
        step = re.search(
            r"- name: Resolve OpenWrt SDK\n.*?run: \|\n(.*?)(?=\n      - name:)",
            workflow,
            re.DOTALL,
        )
        self.assertIsNotNone(step)
        commands = textwrap.dedent(step.group(1))
        parser = "\n".join(
            line for line in commands.splitlines()
            if line.strip().startswith(("sdk_file=", "sdk_hash="))
        )
        self.assertIn("sdk_file=", parser)
        self.assertIn("sdk_hash=", parser)

        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            (directory / "sha256sums").write_text(f"{SDK_HASH} *{SDK_NAME}\n")
            script = directory / "parse.sh"
            script.write_text(
                "set -eu\n"
                + parser
                + f"\ntest \"$sdk_file\" = {SDK_NAME}\n"
                + f"test \"$sdk_hash\" = {SDK_HASH}\n"
            )
            result = subprocess.run(
                ["bash", str(script)], cwd=directory, capture_output=True, text=True
            )
            self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
