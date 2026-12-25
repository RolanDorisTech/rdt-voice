#!/usr/bin/env python3
from pathlib import Path
import hashlib
import runpy
import tempfile

root = Path(__file__).resolve().parents[1]
builder_path = root / "scripts" / "build-custom-dmg.py"
source = builder_path.read_text(encoding="utf-8")
namespace = runpy.run_path(str(builder_path))

is_legacy = namespace["_is_obsolete_guide_archive_asset"]
require_assets = namespace["_require_extracted_guide_assets"]

archive = (
    "Source_Packages/"
    "RDT_Connect_Installation_Guide_HTML_v8_Centered_Larger_Steps_20261016.zip"
)
assert is_legacy(archive)
assert is_legacy({"relative_path": archive})
assert not is_legacy("Guide/ordinary-guide-icon.png")
assert not is_legacy("Source_Packages/unrelated.zip")
print("PASS: only the obsolete macOS guide ZIP entry is replaced.")

assert "guide_assets = _require_extracted_guide_assets(source_guide)" in source
assert "_is_obsolete_guide_archive_asset(" in source
print("PASS: builder validates the extracted guide and adjacent sidecar.")

with tempfile.TemporaryDirectory(prefix="rdt-guide-contract-") as temporary:
    base = Path(temporary)
    guide = base / "Installation_Guide.html"
    sidecar = base / ".rdt-connect-install-guide-assets"
    sidecar.mkdir()

    guide.write_text("<html>test</html>", encoding="utf-8")
    for index in (1, 2, 3):
        (sidecar / f"Open Anyway Step {index}.png").write_bytes(
            f"test-image-{index}".encode("ascii")
        )

    assert require_assets(guide, expected_guide_sha256=None, expected_sidecar_tree_sha256=None, require_canonical=False) == sidecar.resolve()
    print("PASS: extracted HTML and all three adjacent screenshot assets are accepted.")

    (sidecar / "Open Anyway Step 2.png").unlink()
    try:
        require_assets(guide, expected_guide_sha256=None, expected_sidecar_tree_sha256=None, require_canonical=False)
    except RuntimeError as error:
        assert "Open Anyway Step 2.png" in str(error)
    else:
        raise AssertionError("builder accepted a missing screenshot.")

    print("PASS: missing extracted screenshot fails closed.")

print("RDT_CUSTOM_DMG_EXTRACTED_GUIDE_CONTRACT=PASS")
