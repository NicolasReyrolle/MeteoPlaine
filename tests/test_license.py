# SPDX-License-Identifier: AGPL-3.0-or-later

import re
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPDX = "AGPL-3.0-or-later"


class LicenseTests(unittest.TestCase):
    def test_project_license_metadata_and_text(self):
        project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        self.assertEqual(project["project"]["license"], SPDX)
        self.assertIn("GNU AFFERO GENERAL PUBLIC LICENSE", (ROOT / "LICENSE").read_text())
        self.assertIn("](LICENSE)", (ROOT / "README.md").read_text(encoding="utf-8"))

    def test_python_files_have_spdx_header(self):
        for directory in ("src", "tests", ".github/scripts"):
            for path in (ROOT / directory).rglob("*.py"):
                with self.subTest(path=path.relative_to(ROOT)):
                    lines = path.read_text(encoding="utf-8").splitlines()
                    if lines and lines[0].startswith("#!"):
                        lines.pop(0)
                    if lines and re.match(r"^#.*coding[:=]\s*[-\w.]+", lines[0]):
                        lines.pop(0)
                    self.assertTrue(lines)
                    self.assertEqual(lines[0], f"# SPDX-License-Identifier: {SPDX}")
