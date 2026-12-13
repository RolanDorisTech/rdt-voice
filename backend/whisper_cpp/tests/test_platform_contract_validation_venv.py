from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[3]


class PlatformContractValidationEnvironmentTests(unittest.TestCase):
    def test_test_requirements_are_separate_and_pinned(self):
        path = ROOT / "backend/linux/requirements-test.txt"
        self.assertTrue(path.read_text().endswith("\n"))
        self.assertEqual(
            path.read_text().splitlines(),
            [
                "# Test-only dependencies for the cached cross-platform contract environment.",
                "pytest==9.2.0",
                "PyYAML==6.0.4",
            ],
        )

    def test_cache_identity_includes_both_requirement_files(self):
        script = (
            ROOT / ".github/scripts/validate-platform-contracts.sh"
        ).read_text()
        cache_prefix = script.split("CACHE=", 1)[0]
        self.assertIn("backend/linux/requirements-linux.txt", cache_prefix)
        self.assertIn("backend/linux/requirements-test.txt", cache_prefix)

    def test_cached_virtualenv_installs_test_requirements(self):
        script = (
            ROOT / ".github/scripts/validate-platform-contracts.sh"
        ).read_text()
        start = script.index('"$VENV/bin/python" -m pip install')
        end = script.index(
            ': > "$VENV/.requirements-${REQ_HASH}"', start
        )
        install_block = script[start:end]
        self.assertIn("-r backend/linux/requirements-linux.txt", install_block)
        self.assertIn("-r backend/linux/requirements-test.txt", install_block)
        self.assertNotIn("-q", install_block)

    def test_setup_python_cache_tracks_test_requirements(self):
        workflow = (
            ROOT / ".github/workflows/platform-contracts.yml"
        ).read_text()
        lines = workflow.splitlines()
        index = lines.index("          cache-dependency-path: |")
        self.assertEqual(
            lines[index + 1:index + 3],
            [
                "            backend/linux/requirements-linux.txt",
                "            backend/linux/requirements-test.txt",
            ],
        )
        self.assertNotIn(
            "Install cross-platform validation test dependencies",
            workflow,
        )


if __name__ == "__main__":
    unittest.main()
