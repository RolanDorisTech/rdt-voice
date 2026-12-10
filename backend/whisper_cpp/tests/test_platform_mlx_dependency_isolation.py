from pathlib import Path
import re
import unittest


REPO_ROOT = Path(__file__).resolve().parents[3]
MLX_DISTRIBUTIONS = {"mlx", "mlx-whisper", "mlx-lm", "mlxlib"}

PLATFORM_REQUIREMENTS = (
    "backend/linux/requirements-linux.txt",
    "backend/windows/requirements-windows.txt",
    "backend/windows/requirements-windows-x64.txt",
    "backend/windows/requirements-windows-arm64.txt",
)


def requirement_distribution_names(path: Path) -> set[str]:
    names: set[str] = set()
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.partition("#")[0].strip()
        if not line or line.startswith(("-", "--")):
            continue
        match = re.match(r"([A-Za-z0-9][A-Za-z0-9._-]*)", line)
        if match:
            names.add(match.group(1).lower().replace("_", "-"))
    return names


class PlatformMlxDependencyIsolationTests(unittest.TestCase):
    def test_windows_and_linux_manifests_do_not_depend_on_apple_mlx(self) -> None:
        for relative_path in PLATFORM_REQUIREMENTS:
            with self.subTest(manifest=relative_path):
                manifest = REPO_ROOT / relative_path
                self.assertTrue(manifest.is_file(), f"Missing platform manifest: {relative_path}")
                installed = requirement_distribution_names(manifest)
                self.assertTrue(
                    MLX_DISTRIBUTIONS.isdisjoint(installed),
                    f"Apple MLX distributions must not enter {relative_path}: "
                    f"{sorted(MLX_DISTRIBUTIONS.intersection(installed))}",
                )

    def test_linux_qualification_uses_only_linux_requirements_input(self) -> None:
        workflow = (
            REPO_ROOT / ".github/workflows/linux-native-qualification.yml"
        ).read_text(encoding="utf-8")
        self.assertIn("-r backend/linux/requirements-linux.txt", workflow)
        self.assertNotIn("backend/requirements.txt", workflow)
        self.assertNotIn("mlx-whisper", workflow)

    def test_windows_installers_use_architecture_specific_hash_locks(self) -> None:
        cases = (
            (
                ".github/workflows/windows-x64-installer.yml",
                "backend/windows/requirements-windows-x64.txt",
            ),
            (
                ".github/workflows/windows-arm64-installer.yml",
                "backend/windows/requirements-windows-arm64.txt",
            ),
        )
        for workflow_path, lock_path in cases:
            with self.subTest(workflow=workflow_path):
                workflow = (REPO_ROOT / workflow_path).read_text(encoding="utf-8")
                self.assertIn(f"--requirements-lock {lock_path}", workflow)
                self.assertNotIn("backend/requirements.txt", workflow)
                self.assertNotIn("mlx-whisper", workflow)

        windows_installer = (
            REPO_ROOT / "rdt_connect/scripts/prepare-windows-bundle.ps1"
        ).read_text(encoding="utf-8")
        self.assertIn("$RequirementsLock", windows_installer)
        self.assertIn("--require-hashes", windows_installer)

    def test_macOS_mlx_dependency_remains_separate_and_available(self) -> None:
        generic_requirements = (
            REPO_ROOT / "backend/requirements.txt"
        ).read_text(encoding="utf-8")
        self.assertIn("mlx-whisper==0.4.3", generic_requirements)

        for script in (
            "rdt_connect/scripts/prepare-macos-bundle.sh",
            "rdt_connect/scripts/prepare-macos-bundle-preserve.sh",
        ):
            with self.subTest(script=script):
                text = (REPO_ROOT / script).read_text(encoding="utf-8")
                self.assertIn("mlx-whisper", text)


if __name__ == "__main__":
    unittest.main()
