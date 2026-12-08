import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXPECTED = {
    "read", "write", "edit", "apply_patch", "grep", "find", "ls",
    "bash", "exec_command", "write_stdin", "repo_map", "read_block", "symbol_outline",
}


class McpProtocolTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        Path(self.tmp.name, "hello.txt").write_text("one\ntwo\n", encoding="utf-8")
        self.proc = subprocess.Popen(
            [sys.executable, str(ROOT / "server.py"), "--root", self.tmp.name],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )

    def tearDown(self) -> None:
        if self.proc.poll() is None:
            self.proc.stdin.close()
            self.proc.wait(timeout=10)
        self.tmp.cleanup()

    def send(self, payload: dict) -> dict:
        assert self.proc.stdin and self.proc.stdout
        self.proc.stdin.write(json.dumps(payload) + "\n")
        self.proc.stdin.flush()
        line = self.proc.stdout.readline()
        return json.loads(line)

    def test_initialize_and_tools_list(self) -> None:
        init = self.send({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}}})
        self.assertEqual(init["result"]["serverInfo"]["name"], "bash-commander")
        listed = self.send({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        names = {tool["name"] for tool in listed["result"]["tools"]}
        self.assertEqual(names, EXPECTED)
        for tool in listed["result"]["tools"]:
            self.assertIn("description", tool)
            self.assertEqual(tool["inputSchema"]["type"], "object")

    def test_tools_call_read(self) -> None:
        self.send({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
        result = self.send({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "read", "arguments": {"path": "hello.txt"}}})
        text = result["result"]["content"][0]["text"]
        self.assertIn("1→one", text)
        self.assertFalse(result["result"]["isError"])

    def test_tools_call_outside_root_is_error(self) -> None:
        self.send({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
        result = self.send({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "read", "arguments": {"path": "/etc/passwd"}}})
        self.assertTrue(result["result"]["isError"])
        self.assertIn("outside_root", result["result"]["content"][0]["text"])

    def test_missing_argument_is_error(self) -> None:
        self.send({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
        result = self.send({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "read", "arguments": {}}})
        self.assertTrue(result["result"]["isError"])
        self.assertIn("missing_argument", result["result"]["content"][0]["text"])


if __name__ == "__main__":
    unittest.main()
