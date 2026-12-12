import pathlib
import re
import unittest

try:
    import tomllib
except ModuleNotFoundError:  # Python < 3.11
    tomllib = None


def _parse_dependencies(pyproject_text: str):
    if tomllib is not None:
        return tomllib.loads(pyproject_text)["project"]["dependencies"]
    match = re.search(r"dependencies\s*=\s*\[(.*?)\]", pyproject_text, re.DOTALL)
    assert match is not None, "dependencies list not found in pyproject.toml"
    return re.findall(r'"([^"]+)"', match.group(1))


class PackagingSecurityTests(unittest.TestCase):
    def test_runtime_dependencies_have_lower_and_upper_version_bounds(self):
        pyproject = pathlib.Path(__file__).resolve().parents[1] / "pyproject.toml"
        deps = _parse_dependencies(pyproject.read_text(encoding="utf-8"))
        self.assertTrue(deps, "Expected runtime dependencies to be declared")
        for spec in deps:
            with self.subTest(dependency=spec):
                self.assertIn(">=", spec)
                self.assertIn("<", spec)


if __name__ == "__main__":
    unittest.main()
