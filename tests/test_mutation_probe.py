"""Unit tests for `scripts/mutation_probe.py` (editable PYTHONPATH, Windows shlex, bounds, workers)."""

import importlib.util
import os
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT_PATH = (
    Path(__file__).resolve().parents[1]
    / "skills"
    / "legacy-test-harvester"
    / "scripts"
    / "mutation_probe.py"
)


def _load_module():
    spec = importlib.util.spec_from_file_location("lth_script_mutation_probe", SCRIPT_PATH)
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    sys.modules["lth_script_mutation_probe"] = mod
    spec.loader.exec_module(mod)
    return mod


mutation_probe = _load_module()


class TestMutationProbe(unittest.TestCase):
    def test_split_command_strips_outer_quotes_and_preserves_paths(self) -> None:
        parts = mutation_probe._split_command('python -m pytest -k "test_a or test_b" tests/test_mod.py')
        self.assertEqual(parts[0], sys.executable)
        self.assertEqual(parts[1:], ["-m", "pytest", "-k", "test_a or test_b", "tests/test_mod.py"])

    def test_sandbox_env_prepends_work_root_and_src_ahead_of_existing_pythonpath(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            work_root = Path(tmp)
            (work_root / "src").mkdir()
            env = mutation_probe._build_sandbox_env(work_root)
            entries = env["PYTHONPATH"].split(os.pathsep)
            self.assertEqual(entries[0], str(work_root))
            self.assertEqual(entries[1], str(work_root / "src"))

    def test_const_boundary_covers_left_operand_minus_one_and_float_thresholds(self) -> None:
        code = (
            "def check(x: float, y: int) -> bool:\n"
            "    if 10 <= y <= 20 and x >= 100.0 and x <= 0.30:\n"
            "        return True\n"
            "    return False\n"
        )
        sites = mutation_probe._discover_sites("src/m.py", code, None)
        muts = {s.mutated for s in sites if s.operator == "const_boundary"}
        # Left operand 10 -> 11 and 9
        self.assertIn("11 <= y <= 20", muts)
        self.assertIn("9 <= y <= 20", muts)
        # Right operand 20 -> 21 and 19
        self.assertIn("10 <= y <= 21", muts)
        self.assertIn("10 <= y <= 19", muts)
        # Float thresholds: >= 1 uses ±1.0, < 1 uses ±0.01
        self.assertIn("x >= 101.0", muts)
        self.assertIn("x >= 99.0", muts)
        self.assertIn("x <= 0.31", muts)
        self.assertIn("x <= 0.29", muts)

    def test_kills_mutants_in_parallel_and_keeps_repo_untouched(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "src").mkdir()
            (root / "tests").mkdir()
            src_code = (
                "BANNED = {'bot'}\n"
                "def check_user(name: str, age: int) -> bool:\n"
                "    if name in BANNED:\n"
                "        return False\n"
                "    if 18 <= age <= 65:\n"
                "        return True\n"
                "    return False\n"
            )
            src_file = root / "src" / "age.py"
            src_file.write_text(src_code, encoding="utf-8")
            (root / "tests" / "test_age.py").write_text(
                "import unittest\n"
                "from src.age import check_user\n"
                "class T(unittest.TestCase):\n"
                "    def test_boundaries_and_membership(self):\n"
                "        self.assertIs(check_user('bot', 30), False)\n"
                "        self.assertIs(check_user('alice', 17), False)\n"
                "        self.assertIs(check_user('alice', 18), True)\n"
                "        self.assertIs(check_user('alice', 65), True)\n"
                "        self.assertIs(check_user('alice', 66), False)\n",
                encoding="utf-8",
            )

            res = mutation_probe.run_mutation_probe(
                root=root,
                source_files=["src/age.py"],
                test_cmd="python -m unittest discover -s tests",
                max_mutants=30,
                min_score=95.0,
                workers=2,
            )
            self.assertTrue(res["ok"])
            self.assertEqual(res["workers_used"], 2)
            self.assertEqual(res["mutation_score_pct"], 100.0)
            self.assertEqual(res["survived_count"], 0)
            self.assertEqual(src_file.read_text(encoding="utf-8"), src_code)

    def test_exposes_surviving_chained_comparison_mutant_and_supports_function_filter(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "src").mkdir()
            (root / "tests").mkdir()
            (root / "src" / "bounds.py").write_text(
                "def in_window(x: int) -> bool:\n"
                "    if 10 <= x <= 20:\n"
                "        return True\n"
                "    return False\n"
                "\n"
                "def untouched(y: int) -> int:\n"
                "    return y + 1\n",
                encoding="utf-8",
            )
            (root / "tests" / "test_bounds.py").write_text(
                "import unittest\n"
                "from src.bounds import in_window\n"
                "class T(unittest.TestCase):\n"
                "    def test_window(self):\n"
                "        self.assertIs(in_window(9), False)\n"
                "        self.assertIs(in_window(10), True)\n"
                "        self.assertIs(in_window(15), True)\n"
                "        self.assertIs(in_window(25), False)\n",
                encoding="utf-8",
            )

            res = mutation_probe.run_mutation_probe(
                root=root,
                source_files=["src/bounds.py"],
                function_filters=["src/bounds.py:in_window"],
                test_cmd="python -m unittest discover -s tests",
                max_mutants=20,
                min_score=95.0,
                workers=2,
            )
            self.assertFalse(res["ok"])
            for m in res["survived"]:
                self.assertLessEqual(m["line"], 4)
            mutated_texts = [m["mutated"] for m in res["survived"]]
            self.assertTrue(any("10 <= x < 20" in s for s in mutated_texts))


if __name__ == "__main__":
    unittest.main()
