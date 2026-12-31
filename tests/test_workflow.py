import hashlib
import http.server
import os
import re
import subprocess
import tempfile
import threading
import textwrap
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SDK_NAME = "openwrt-sdk-24.10.0-rockchip-armv8_gcc-13.3.0_musl.Linux-x86_64.tar.zst"
SDK_HASH = "f61047b0edf02049d0a4c9df3192e682505d5f5e1fed33a3641db80f60232d18"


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
        curl = binary / "curl"
        curl.write_text("""#!/bin/sh
printf 'called\\n' >> curl.calls
while [ "$#" -gt 0 ]; do
    if [ "$1" = --output ]; then
        cp fixture "$2"
        [ "$CURL_FAILURE" != 1 ] || exit 28
        exit 0
    fi
    shift
done
exit 2
""")
        curl.chmod(0o755)
        (directory / "fixture").write_bytes(contents)
        env = dict(os.environ, SDK_FILE=SDK_NAME,
                   SDK_HASH=hashlib.sha256(contents).hexdigest(),
                   SDK_BASE_URL="https://example.invalid", CURL_FAILURE=str(int(failure)))
        script = 'PATH="$PWD/bin:$PATH"\n' + self.sdk_step("Download and verify OpenWrt SDK")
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
            self.assertEqual((directory / "curl.calls").read_text(), "called\n")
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
            self.assertFalse((directory / "curl.calls").exists())

    def test_failed_download_does_not_publish_partial_archive(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            result = self.run_download(directory, failure=True)
            self.assertEqual(result.returncode, 28, result.stderr)
            self.assertFalse((directory / "sdk-cache" / SDK_NAME).exists())
            self.assertNotIn("Verifying", result.stdout)

    def test_transient_http_failure_is_retried_with_real_curl(self):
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
                result = subprocess.run(
                    ["bash", "-e", "-o", "pipefail", "-c",
                     self.sdk_step("Download and verify OpenWrt SDK")],
                    cwd=temp, env=env, capture_output=True, text=True, timeout=10,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(len(attempts), 2)
                self.assertEqual((Path(temp) / "sdk-cache" / SDK_NAME).read_bytes(), contents)
        finally:
            server.shutdown()
            server.server_close()
            thread.join()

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
                script = script.replace("--max-time 120", "--max-time 3")
                script = script.replace("--speed-time 20", "--speed-time 1")
                script = script.replace("--retry 2", "--retry 0")
                result = subprocess.run(["bash", "-e", "-o", "pipefail", "-c", script],
                                        cwd=temp, env=env, capture_output=True, text=True, timeout=10)
                self.assertEqual(result.returncode, 28, result.stderr)
                self.assertFalse((Path(temp) / "sdk-cache" / SDK_NAME).exists())
                self.assertNotIn("Verifying", result.stdout)
        finally:
            release.set()
            server.shutdown()
            server.server_close()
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
