"""Check the restricted test entry point without starting containers."""

import io
import os
import runpy
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent


@patch.dict(os.environ, {"TEST_LABELS": ""})
class CiEntrypointTests(unittest.TestCase):
    def setUp(self):
        patcher = patch("socket.getaddrinfo")
        self.getaddrinfo = patcher.start()
        self.addCleanup(patcher.stop)

    def run_script(self, *arguments, status=0):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shutil.copy2(ROOT / "runtests", root / "runtests")
            (root / "tests").mkdir()
            (root / "tests" / "runtests.py").write_text(
                "import unittest\n"
                "class TestExample(unittest.TestCase):\n"
                "    def test_example(self): pass\n"
                "class TestHelper:\n"
                "    def test_action(self): pass\n"
            )
            fake = root / "make"
            fake.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\nexit "$STATUS"\n')
            fake.chmod(0o755)
            return subprocess.run(
                [str(root / "runtests"), *arguments],
                cwd=root,
                env={
                    **os.environ,
                    "PATH": f"{root}:{os.environ['PATH']}",
                    "STATUS": str(status),
                },
                capture_output=True,
                text=True,
            )

    def test_default_and_focused_labels(self):
        result = self.run_script("TestExample.test_example", "-q")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            result.stdout.splitlines(),
            ["develop-pythontests", "TEST_LABELS=TestExample.test_example -q"],
        )

    def test_rejects_unsafe_arguments_and_non_test_classes(self):
        for argument in (
            "--locals",
            "TestExample.setUpClass",
            "TestHelper.test_action",
            "../test.py",
        ):
            with self.subTest(argument=argument):
                result = self.run_script(argument)
                self.assertEqual(result.returncode, 2)
                self.assertIn("unsupported", result.stderr.lower())
                self.assertEqual(result.stdout, "")

    def test_returns_runner_status(self):
        self.assertEqual(self.run_script(status=17).returncode, 17)

    def test_full_run_finishes_with_ci_tests(self):
        with patch.object(sys, "argv", ["runtests"]):
            with patch("os.execvp", side_effect=SystemExit(0)):
                with patch("subprocess.call", return_value=0) as call:
                    with self.assertRaises(SystemExit) as result:
                        runpy.run_path(str(ROOT / "runtests"), run_name="__main__")
        self.assertEqual(result.exception.code, 0)
        self.assertEqual(
            [item.args[0] for item in call.call_args_list],
            [
                ["make", "develop-pythontests", "TEST_LABELS="],
                [
                    sys.executable,
                    "-m",
                    "unittest",
                    "discover",
                    "-s",
                    "tests",
                    "-p",
                    "test_ci_*.py",
                ],
            ],
        )

    def test_focused_ci_test_uses_entry_point(self):
        for name in (
            "test_ci_installer.py",
            "test_ci_apt_cache.py",
            "test_ci_hosts.py",
        ):
            with self.subTest(name=name):
                with patch.object(sys, "argv", ["runtests", f"tests/{name}"]):
                    with patch("subprocess.call", return_value=0) as call:
                        with self.assertRaises(SystemExit) as result:
                            runpy.run_path(str(ROOT / "runtests"), run_name="__main__")
                self.assertEqual(result.exception.code, 0)
                call.assert_called_once_with(
                    [
                        sys.executable,
                        "-m",
                        "unittest",
                        "discover",
                        "-s",
                        "tests",
                        "-p",
                        name,
                    ],
                )

    def test_extra_test_failure_is_reported(self):
        with patch.object(sys, "argv", ["runtests"]):
            with patch("subprocess.call", side_effect=[0, 1]):
                with self.assertRaises(SystemExit) as result:
                    runpy.run_path(str(ROOT / "runtests"), run_name="__main__")
        self.assertEqual(result.exception.code, 1)

    def test_make_runtests_target_is_not_shadowed_by_the_entry_point(self):
        result = subprocess.run(
            ["make", "-n", "runtests"], cwd=ROOT, capture_output=True, text=True
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("make develop-runtests", result.stdout)

    def test_make_forwards_selected_labels_to_runner(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shutil.copy2(ROOT / "Makefile", root / "Makefile")
            (root / ".env").touch()
            for name, script in (
                ("docker", "#!/bin/sh\nexit 0\n"),
                ("runtests", '#!/bin/sh\nprintf "%s\\n" "$TEST_LABELS"\n'),
            ):
                path = root / name
                path.write_text(script)
                path.chmod(0o755)
            result = subprocess.run(
                ["make", "develop-runtests", "TEST_LABELS=TestExample"],
                cwd=root,
                env={**os.environ, "PATH": f"{root}:{os.environ['PATH']}"},
                capture_output=True,
                text=True,
            )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("\nTestExample\n", result.stdout)

    def test_runner_validates_labels_from_make_environment(self):
        with patch.object(sys, "argv", ["runtests"]):
            with patch.dict(os.environ, {"TEST_LABELS": "invalid;command"}):
                with patch("sys.stderr", new_callable=io.StringIO) as stderr:
                    with patch("subprocess.call", return_value=0):
                        with self.assertRaises(SystemExit) as result:
                            runpy.run_path(str(ROOT / "runtests"), run_name="__main__")
        self.assertEqual(result.exception.code, 2)
        self.assertIn("Unsupported test argument", stderr.getvalue())

    def test_runner_selects_labels_from_make_environment(self):
        with patch.object(sys, "argv", ["runtests"]):
            with patch.dict(os.environ, {"TEST_LABELS": "Test0Preconditions -v"}):
                with patch("os.execvp", side_effect=SystemExit(0)) as execute:
                    with self.assertRaises(SystemExit) as result:
                        runpy.run_path(str(ROOT / "runtests"), run_name="__main__")
        self.assertEqual(result.exception.code, 0)
        self.assertEqual(
            execute.call_args.args,
            (
                "make",
                ["make", "develop-pythontests", "TEST_LABELS=Test0Preconditions -v"],
            ),
        )
