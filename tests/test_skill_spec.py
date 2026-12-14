"""Validate SKILL.md frontmatter, portable paths, progressive disclosure budget, scripts, and hooks."""

import json
import re
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SKILL_DIR = REPO_ROOT / "skills" / "legacy-test-harvester"
SKILL_MD = SKILL_DIR / "SKILL.md"


class TestSkillSpec(unittest.TestCase):
    def test_frontmatter_portable_paths_and_line_budget(self) -> None:
        text = SKILL_MD.read_text(encoding="utf-8")
        lines = text.splitlines()
        self.assertLessEqual(len(lines), 180, "SKILL.md should stay concise for progressive disclosure")
        self.assertEqual(lines[0].strip(), "---")

        end_idx = lines.index("---", 1)
        frontmatter = "\n".join(lines[1:end_idx])
        self.assertRegex(frontmatter, r"(?m)^name:\s*legacy-test-harvester\s*$")
        self.assertRegex(frontmatter, r"(?m)^description:\s*")
        self.assertGreater(len(frontmatter), 80)

        # Ensure SKILL.md uses portable <SKILL_DIR> rather than hardcoded repo-root path
        self.assertNotIn("python skills/legacy-test-harvester/scripts/", text)
        self.assertIn("<SKILL_DIR>/scripts/", text)

    def test_all_relative_markdown_links_exist(self) -> None:
        text = SKILL_MD.read_text(encoding="utf-8")
        rel_links = re.findall(r"\[[^\]]+\]\((\./[^)]+)\)", text)
        self.assertGreaterEqual(len(rel_links), 8)
        for rel in rel_links:
            target = (SKILL_DIR / rel).resolve()
            self.assertTrue(target.exists(), f"Broken relative link in SKILL.md: {rel}")

    def test_all_five_scripts_and_hooks_template_exist(self) -> None:
        for script_name in (
            "source_guard.py",
            "coverage_gap.py",
            "test_quality_lint.py",
            "mutation_probe.py",
            "pre_write_guard.py",
        ):
            self.assertTrue((SKILL_DIR / "scripts" / script_name).is_file())

        hooks_path = SKILL_DIR / "examples" / "hooks.json"
        self.assertTrue(hooks_path.is_file())
        parsed = json.loads(hooks_path.read_text(encoding="utf-8"))
        self.assertIn("hooks", parsed)
        self.assertIn("PreToolUse", parsed["hooks"])
        cmd = parsed["hooks"]["PreToolUse"][0]["hooks"][0]["command"]
        self.assertNotIn("skills/legacy-test-harvester/scripts/", cmd)


if __name__ == "__main__":
    unittest.main()
