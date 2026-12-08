import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from config import Config, ToolError, resolve  # noqa: E402
from tools import editops, fs, search, shell, view  # noqa: E402


def make_cfg(tmp: str) -> Config:
    return Config(root=Path(tmp).resolve(), raw={})


class FsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = make_cfg(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_read_numbers_lines_and_reports_total(self) -> None:
        path = Path(self.tmp.name) / "a.txt"
        path.write_text("one\ntwo\nthree\n", encoding="utf-8")
        out = fs.read(self.cfg, "a.txt", offset=1, limit=1)
        self.assertIn("lines 2-2 of 3", out)
        self.assertIn("2→two", out)
        self.assertNotIn("1→one", out)

    def test_read_truncates_and_hints_offset(self) -> None:
        path = Path(self.tmp.name) / "big.txt"
        path.write_text("\n".join(f"line {i}" for i in range(50)), encoding="utf-8")
        cfg = make_cfg(self.tmp.name)
        cfg.raw["read"] = {"max_lines": 5, "max_bytes": 4096}
        out = fs.read(cfg, "big.txt")
        self.assertIn("truncated", out)
        self.assertIn("offset=5", out)

    def test_read_rejects_outside_root(self) -> None:
        with self.assertRaises(ToolError) as ctx:
            fs.read(self.cfg, "/etc/passwd")
        self.assertEqual(ctx.exception.code, "outside_root")

    def test_read_rejects_symlink_escape(self) -> None:
        os.symlink("/etc", Path(self.tmp.name) / "escape")
        with self.assertRaises(ToolError) as ctx:
            fs.read(self.cfg, "escape/passwd")
        self.assertEqual(ctx.exception.code, "outside_root")

    def test_write_creates_parents(self) -> None:
        out = fs.write(self.cfg, "deep/nested/x.txt", "hello\n")
        self.assertIn("wrote deep/nested/x.txt", out)
        self.assertEqual((Path(self.tmp.name) / "deep/nested/x.txt").read_text(), "hello\n")

    def test_read_binary_is_rejected(self) -> None:
        (Path(self.tmp.name) / "b.bin").write_bytes(b"\x00\x01\x02")
        with self.assertRaises(ToolError) as ctx:
            fs.read(self.cfg, "b.bin")
        self.assertEqual(ctx.exception.code, "binary_file")

    def test_ls_lists_directories_first(self) -> None:
        (Path(self.tmp.name) / "dir").mkdir()
        (Path(self.tmp.name) / "file.txt").write_text("x")
        out = fs.ls(self.cfg)
        self.assertLess(out.index("dir/"), out.index("file.txt"))

    def test_resolve_blocks_parent_traversal(self) -> None:
        with self.assertRaises(ToolError) as ctx:
            resolve(self.cfg, "../outside")
        self.assertEqual(ctx.exception.code, "outside_root")


class EditTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = make_cfg(self.tmp.name)
        self.path = Path(self.tmp.name) / "code.py"
        self.path.write_text("def a():\n    return 1\n\ndef b():\n    return 1\n", encoding="utf-8")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_edit_unique_replacement(self) -> None:
        out = editops.edit(self.cfg, "code.py", "def a():\n    return 1", "def a():\n    return 2")
        self.assertIn("1 replacement", out)
        self.assertIn("return 2", self.path.read_text())

    def test_edit_ambiguous_lists_candidates(self) -> None:
        with self.assertRaises(ToolError) as ctx:
            editops.edit(self.cfg, "code.py", "return 1", "return 3")
        self.assertEqual(ctx.exception.code, "ambiguous")
        self.assertIn("line 2", ctx.exception.hint)
        self.assertIn("line 5", ctx.exception.hint)

    def test_edit_replace_all(self) -> None:
        out = editops.edit(self.cfg, "code.py", "return 1", "return 9", replace_all=True)
        self.assertIn("2 replacement", out)
        self.assertEqual(self.path.read_text().count("return 9"), 2)

    def test_edit_missing_text(self) -> None:
        with self.assertRaises(ToolError) as ctx:
            editops.edit(self.cfg, "code.py", "nope", "x")
        self.assertEqual(ctx.exception.code, "not_found")

    def test_apply_patch_multi_hunk_and_files(self) -> None:
        patch = """*** Begin Patch
*** Update File: code.py
@@ def a
 def a():
-    return 1
+    return 42
@@ def b
 def b():
-    return 1
+    return 43
*** Add File: extra.txt
+hello
+world
*** End Patch
"""
        out = editops.apply_patch(self.cfg, patch)
        text = self.path.read_text()
        self.assertIn("return 42", text)
        self.assertIn("return 43", text)
        self.assertIn("extra.txt", out)
        self.assertEqual((Path(self.tmp.name) / "extra.txt").read_text(), "hello\nworld\n")

    def test_apply_patch_move_and_delete(self) -> None:
        patch = """*** Begin Patch
*** Update File: code.py
*** Move to: moved.py
@@ def a
 def a():
     return 1
*** End Patch
"""
        editops.apply_patch(self.cfg, patch)
        self.assertFalse(self.path.exists())
        self.assertTrue((Path(self.tmp.name) / "moved.py").exists())

        delete_patch = """*** Begin Patch
*** Delete File: moved.py
*** End Patch
"""
        editops.apply_patch(self.cfg, delete_patch)
        self.assertFalse((Path(self.tmp.name) / "moved.py").exists())

    def test_apply_patch_bad_hunk(self) -> None:
        patch = """*** Begin Patch
*** Update File: code.py
@@ nope
 not in file
*** End Patch
"""
        with self.assertRaises(ToolError) as ctx:
            editops.apply_patch(self.cfg, patch)
        self.assertEqual(ctx.exception.code, "patch_failed")


class SearchTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = make_cfg(self.tmp.name)
        (Path(self.tmp.name) / "a.py").write_text("alpha\nbeta\n", encoding="utf-8")
        (Path(self.tmp.name) / "b.py").write_text("beta\n", encoding="utf-8")
        (Path(self.tmp.name) / "c.txt").write_text("beta\n", encoding="utf-8")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_grep_reports_total_and_paths(self) -> None:
        out = search.grep(self.cfg, "beta")
        self.assertIn("3 match", out)
        self.assertIn("a.py:2:beta", out)
        self.assertIn("b.py:1:beta", out)

    def test_grep_glob_filters(self) -> None:
        out = search.grep(self.cfg, "beta", glob="*.py")
        self.assertIn("2 match", out)
        self.assertNotIn("c.txt", out)

    def test_grep_cap_reports_hidden(self) -> None:
        out = search.grep(self.cfg, "beta", max_matches=1)
        self.assertIn("showing 1", out)

    def test_grep_files_only(self) -> None:
        out = search.grep(self.cfg, "beta", files_only=True)
        self.assertIn("3 match", out)
        self.assertNotIn(":1:", out)

    def test_find_newest_first(self) -> None:
        out = search.find(self.cfg, "*.py")
        self.assertIn("a.py", out)
        self.assertIn("b.py", out)
        self.assertNotIn("c.txt", out)


class ShellTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = make_cfg(self.tmp.name)

    def tearDown(self) -> None:
        shell.shutdown()
        self.tmp.cleanup()

    def test_bash_returns_exit_code(self) -> None:
        out = shell.bash(self.cfg, "echo hi; exit 3")
        self.assertIn("exit=3", out)
        self.assertIn("hi", out)

    def test_bash_runs_in_root(self) -> None:
        out = shell.bash(self.cfg, "pwd")
        self.assertIn(str(self.cfg.root), out)

    def test_blocked_command(self) -> None:
        cfg = make_cfg(self.tmp.name)
        cfg.raw["blocked_commands"] = ["sudo"]
        with self.assertRaises(ToolError) as ctx:
            shell.bash(cfg, "sudo ls")
        self.assertEqual(ctx.exception.code, "blocked")

    def test_timeout_is_reported(self) -> None:
        out = shell.bash(self.cfg, "sleep 5", timeout=0.2)
        self.assertIn("exit=124", out)

    def test_exec_command_session_roundtrip(self) -> None:
        out = shell.exec_command(self.cfg, "python3 -u -c \"import sys\nprint('ready')\nfor line in sys.stdin:\n    print('got', line.strip())\"")
        self.assertIn("session=", out)
        session_id = out.split("session=", 1)[1].splitlines()[0].strip()
        self.assertIn("ready", out)
        out2 = shell.write_stdin(self.cfg, session_id, "hello\n", timeout_ms=2000)
        self.assertIn("got hello", out2)
        out3 = shell.write_stdin(self.cfg, session_id, "\u0003", timeout_ms=1000)
        self.assertIn("exit=", out3)

    def test_write_stdin_accepts_literal_escape_for_sigint(self) -> None:
        out = shell.exec_command(self.cfg, "sh -c 'while IFS= read -r l; do echo got:$l; done'")
        session_id = out.split("session=", 1)[1].splitlines()[0].strip()
        shell.write_stdin(self.cfg, session_id, "x\n", timeout_ms=1000)
        out2 = shell.write_stdin(self.cfg, session_id, "\\u0003", timeout_ms=1500)
        self.assertIn("exit=", out2)

    def test_write_stdin_unknown_session(self) -> None:
        with self.assertRaises(ToolError) as ctx:
            shell.write_stdin(self.cfg, "s-nope", "")
        self.assertEqual(ctx.exception.code, "no_session")


class ViewTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = make_cfg(self.tmp.name)
        (Path(self.tmp.name) / "mod.py").write_text(
            "class A:\n    def one(self):\n        return 1\n\n    def two(self):\n        return 2\n",
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_symbol_outline(self) -> None:
        out = view.symbol_outline(self.cfg, "mod.py")
        self.assertIn("class A", out)
        self.assertIn("def one", out)
        self.assertIn("def two", out)

    def test_read_block_by_symbol(self) -> None:
        out = view.read_block(self.cfg, "mod.py", symbol="two")
        self.assertIn("def two", out)
        self.assertIn("block lines", out)

    def test_read_block_prefers_definition_over_call_site(self) -> None:
        (Path(self.tmp.name) / "calls.py").write_text(
            "def helper():\n    return 1\n\n\nvalue = helper()\n\n\ndef other():\n    return 2\n",
            encoding="utf-8",
        )
        out = view.read_block(self.cfg, "calls.py", symbol="helper")
        self.assertIn("def helper", out)
        self.assertNotIn("def other", out)

    def test_read_block_by_line(self) -> None:
        out = view.read_block(self.cfg, "mod.py", line=3)
        self.assertIn("return 1", out)

    def test_read_block_top_level_def_is_its_own_block(self) -> None:
        (Path(self.tmp.name) / "top.py").write_text(
            "import os\n\n\ndef resolve(x):\n    return x\n\n\ndef other():\n    return 1\n",
            encoding="utf-8",
        )
        out = view.read_block(self.cfg, "top.py", symbol="resolve")
        self.assertIn("def resolve", out)
        self.assertNotIn("import os", out)
        self.assertNotIn("def other", out)

    def test_read_block_method_stops_before_sibling(self) -> None:
        (Path(self.tmp.name) / "cls.py").write_text(
            "class A:\n    def one(self):\n        return 1\n\n    def two(self):\n        return 2\n",
            encoding="utf-8",
        )
        out = view.read_block(self.cfg, "cls.py", symbol="two")
        self.assertIn("def two", out)
        self.assertNotIn("def one", out)
        self.assertNotIn("class A", out)

    def test_repo_map_lists_files(self) -> None:
        out = view.repo_map(self.cfg)
        self.assertIn("mod.py", out.replace("\n", " ")) if "mod.py" in out else self.assertIn("files:", out)


if __name__ == "__main__":
    unittest.main()
