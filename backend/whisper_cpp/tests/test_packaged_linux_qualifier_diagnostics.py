from __future__ import annotations

import ast
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
QUALIFIER = ROOT / ".github" / "scripts" / "qualify-packaged-linux-backend.py"
SOURCE = QUALIFIER.read_text(encoding="utf-8")
TREE = ast.parse(SOURCE, filename=str(QUALIFIER))
HELPERS = [
    node for node in TREE.body
    if isinstance(node, ast.FunctionDef) and node.name == "_read_backend_log_tail"
]
if len(HELPERS) != 1:
    raise RuntimeError("Expected exactly one backend log-tail helper.")

NAMESPACE = {}
exec(
    compile(ast.Module(body=HELPERS, type_ignores=[]), str(QUALIFIER), "exec"),
    NAMESPACE,
)
read_tail = NAMESPACE["_read_backend_log_tail"]


class PackagedLinuxQualifierDiagnosticsTests(unittest.TestCase):
    def test_backend_log_tail_is_bounded_and_keeps_latest_lines(self):
        with tempfile.TemporaryDirectory() as temp:
            log = Path(temp) / "backend.log"
            log.write_text(
                "\n".join(f"entry-{i:02d} " + ("x" * 350) for i in range(40)),
                encoding="utf-8",
            )
            tail = read_tail(log)

        self.assertLessEqual(len(tail), 4800)
        self.assertLessEqual(len(tail.splitlines()), 20)
        self.assertIn("entry-39", tail)
        self.assertNotIn("entry-00", tail)

    def test_missing_backend_log_returns_bounded_diagnostic(self):
        with tempfile.TemporaryDirectory() as temp:
            tail = read_tail(Path(temp) / "missing.log")

        self.assertEqual(tail, "<backend log unavailable: FileNotFoundError>")

    def test_early_exit_path_emits_and_records_backend_log_tail(self):
        self.assertEqual(
            SOURCE.count("backend_log_tail = _read_backend_log_tail(log_path)"),
            1,
        )
        self.assertIn("backend_exit_code_before_health", SOURCE)
        self.assertIn("backend_log_tail_on_early_exit", SOURCE)
        self.assertIn("RDT_PACKAGED_BACKEND_EARLY_EXIT_LOG_BEGIN", SOURCE)
        self.assertIn("RDT_PACKAGED_BACKEND_EARLY_EXIT_LOG_END", SOURCE)

    def test_backend_command_is_recorded_before_process_spawn(self):
        from pathlib import Path

        qualifier_path = (
            Path(__file__).resolve().parents[3]
            / ".github/scripts/qualify-packaged-linux-backend.py"
        )
        source = qualifier_path.read_text(encoding="utf-8")

        command_pos = source.index("backend_command = [")
        report_pos = source.index(
            'report["backend_command"] = list(backend_command)'
        )
        identity_pos = source.index(
            'report["backend_launch_identity"] = launch_identity'
        )
        identity_log_pos = source.index("RDT_PACKAGED_BACKEND_LAUNCH=")
        command_log_pos = source.index("RDT_PACKAGED_BACKEND_COMMAND=")
        spawn_pos = source.index("subprocess.Popen(", command_pos)

        self.assertLess(command_pos, report_pos)
        self.assertLess(report_pos, identity_pos)
        self.assertLess(identity_pos, identity_log_pos)
        self.assertLess(identity_log_pos, command_log_pos)
        self.assertLess(command_log_pos, spawn_pos)

        for required_field in (
            '"backend_path": str(backend)',
            '"backend_sha256": report["backend_sha256"]',
            '"backend_size_bytes": backend.stat().st_size',
            '"worker_path": str(worker)',
            '"worker_sha256": report["worker_sha256"]',
            '"worker_size_bytes": worker.stat().st_size',
            '"argv": list(backend_command)',
            '"benchmark_report_env_present": bool(env.get("RDT_BENCHMARK_REPORT_PATH"))',
            '"benchmark_profile_env_present": bool(env.get("RDT_BENCHMARK_PROFILE_PATH"))',
        ):
            self.assertIn(required_field, source)

    def test_launch_identity_and_early_exit_diagnostics_are_persisted(self):
        from pathlib import Path

        qualifier_path = (
            Path(__file__).resolve().parents[3]
            / ".github/scripts/qualify-packaged-linux-backend.py"
        )
        source = qualifier_path.read_text(encoding="utf-8")

        launch_identity_pos = source.index(
            'report["backend_launch_identity"] = launch_identity'
        )
        command_pos = source.index("backend_command = [")
        spawn_pos = source.index("subprocess.Popen(", command_pos)
        exit_code_pos = source.index(
            'report["backend_exit_code_before_health"] = proc.returncode',
            spawn_pos,
        )
        early_tail_pos = source.index(
            'report["backend_log_tail_on_early_exit"] = backend_log_tail',
            exit_code_pos,
        )
        early_exit_pos = source.index(
            'raise RuntimeError(f"packaged_backend_exited_before_health code={proc.returncode}")',
            early_tail_pos,
        )
        final_tail_pos = source.index(
            'report["backend_log_tail"] = _read_backend_log_tail(log_path, max_lines=80, max_chars=12000)',
            early_exit_pos,
        )
        persist_pos = source.index(
            "args.output_json.write_text(json.dumps(report, indent=2, ensure_ascii=False)",
            final_tail_pos,
        )

        self.assertLess(command_pos, launch_identity_pos)
        self.assertLess(launch_identity_pos, spawn_pos)
        self.assertLess(spawn_pos, exit_code_pos)
        self.assertLess(exit_code_pos, early_tail_pos)
        self.assertLess(early_tail_pos, early_exit_pos)
        self.assertLess(early_exit_pos, final_tail_pos)
        self.assertLess(final_tail_pos, persist_pos)

    def test_persisted_backend_log_tails_are_read_incrementally_and_bounded(self):
        import ast
        from pathlib import Path

        qualifier_path = (
            Path(__file__).resolve().parents[3]
            / ".github/scripts/qualify-packaged-linux-backend.py"
        )
        source = qualifier_path.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(qualifier_path))
        reader = next(
            node for node in tree.body
            if isinstance(node, ast.FunctionDef)
            and node.name == "_read_backend_log_tail"
        )
        reader_source = "\\n".join(
            source.splitlines()[reader.lineno - 1:reader.end_lineno]
        )

        self.assertIn("stream.readline(4096)", reader_source)
        self.assertIn("max_line_chars = min(300, max_chars)", reader_source)
        self.assertIn("line_prefix += chunk[:remaining]", reader_source)
        self.assertNotIn("read_text(", reader_source)

        persisted_tails = [
            node for node in ast.walk(tree)
            if isinstance(node, ast.Assign)
            and any(
                isinstance(target, ast.Subscript)
                and isinstance(target.value, ast.Name)
                and target.value.id == "report"
                and isinstance(target.slice, ast.Constant)
                and target.slice.value == "backend_log_tail"
                for target in node.targets
            )
        ]
        self.assertEqual(len(persisted_tails), 2)

        for assignment in persisted_tails:
            self.assertTrue(
                any(
                    isinstance(child, ast.Call)
                    and isinstance(child.func, ast.Name)
                    and child.func.id == "_read_backend_log_tail"
                    for child in ast.walk(assignment.value)
                )
            )

        self.assertEqual(source.count("max_lines=80, max_chars=12000"), 2)



if __name__ == "__main__":
    unittest.main()
