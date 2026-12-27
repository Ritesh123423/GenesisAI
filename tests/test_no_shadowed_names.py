"""A name defined twice in one class body silently replaces the first: a routing pattern or a method edited in one
place keeps behaving as the other. This scans every class in the package for that."""

import ast
import pathlib
import unittest

PACKAGE = pathlib.Path(__file__).resolve().parent.parent / "audit_agent"


def _defined(node: ast.stmt) -> list[str]:
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        decorators = {getattr(d, "attr", getattr(d, "id", "")) for d in node.decorator_list}
        if decorators & {"setter", "getter", "deleter", "overload", "register"}:
            return []  # a property's setter, an overload or a singledispatch case reuses the name on purpose
        return [node.name]
    if isinstance(node, ast.Assign):
        return [t.id for t in node.targets if isinstance(t, ast.Name)]
    if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.value is not None:
        return [node.target.id]
    return []


class NoShadowedNamesTest(unittest.TestCase):
    def test_no_class_defines_a_name_twice(self):
        problems = []
        for path in sorted(PACKAGE.rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for cls in [n for n in ast.walk(tree) if isinstance(n, ast.ClassDef)]:
                seen: dict[str, int] = {}
                for node in cls.body:
                    for name in _defined(node):
                        if name in seen:
                            problems.append(f"{path.relative_to(PACKAGE.parent)}:{node.lineno} {cls.name}.{name} "
                                            f"(first at line {seen[name]})")
                        seen.setdefault(name, node.lineno)
        self.assertEqual(problems, [], "names defined twice in a class:\n" + "\n".join(problems))


if __name__ == "__main__":
    unittest.main()
