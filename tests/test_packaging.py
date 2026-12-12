import ast
import pathlib
import unittest

try:
    import tomllib
except ModuleNotFoundError:  # Python < 3.11
    try:
        import tomli as tomllib
    except ModuleNotFoundError:
        tomllib = None

try:
    from packaging.requirements import Requirement
except ModuleNotFoundError:
    Requirement = None


def _parse_dependencies(pyproject_text: str):
    if tomllib is not None:
        return tomllib.loads(pyproject_text)["project"]["dependencies"]
    # Minimal [project]-scoped fallback for Python < 3.11 without tomli.
    in_project = False
    collecting = False
    buf = []
    for raw_line in pyproject_text.splitlines():
        stripped = raw_line.strip()
        if not collecting:
            if stripped.startswith("[") and stripped.endswith("]"):
                in_project = stripped == "[project]"
            elif in_project and stripped.startswith("dependencies") and "=" in stripped:
                rhs = stripped.split("=", 1)[1].strip()
                buf.append(rhs)
                if rhs.endswith("]"):
                    return ast.literal_eval("".join(buf))
                collecting = True
        else:
            code = raw_line.split("#", 1)[0].strip()
            buf.append(code)
            if code.endswith("]"):
                return ast.literal_eval("".join(buf))
    raise AssertionError("dependencies list not found under [project] in pyproject.toml")


def _has_lower_and_upper_bounds(spec: str) -> bool:
    if Requirement is not None:
        req = Requirement(spec)
        ops = {s.operator for s in req.specifier}
        if "==" in ops or "~=" in ops:
            return True
        return bool(ops & {">=", ">"}) and bool(ops & {"<=", "<"})
    # Strip environment marker before checking specifier operators.
    spec_part = spec.split(";", 1)[0]
    if "==" in spec_part or "~=" in spec_part:
        return True
    return (">=" in spec_part or ">" in spec_part) and ("<=" in spec_part or "<" in spec_part)


class PackagingSecurityTests(unittest.TestCase):
    def test_runtime_dependencies_have_lower_and_upper_version_bounds(self):
        pyproject = pathlib.Path(__file__).resolve().parents[1] / "pyproject.toml"
        deps = _parse_dependencies(pyproject.read_text(encoding="utf-8"))
        self.assertTrue(deps, "Expected runtime dependencies to be declared")
        for spec in deps:
            with self.subTest(dependency=spec):
                self.assertTrue(_has_lower_and_upper_bounds(spec), f"Unbounded dependency: {spec}")

    def test_bound_checker_distinguishes_markers_and_valid_specifiers(self):
        self.assertTrue(_has_lower_and_upper_bounds("rich>=13.0,<16"))
        self.assertTrue(_has_lower_and_upper_bounds("rich==15.0.0"))
        self.assertTrue(_has_lower_and_upper_bounds("rich~=15.0"))
        self.assertFalse(_has_lower_and_upper_bounds("rich"))
        self.assertFalse(_has_lower_and_upper_bounds("rich>=13.0; python_version < '3.12'"))


if __name__ == "__main__":
    unittest.main()
