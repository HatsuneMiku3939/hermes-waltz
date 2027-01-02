"""Guardrail test enforcing an acyclic runtime import graph across waltz/."""

from __future__ import annotations

import ast
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[3]
_WALTZ_ROOT = _REPO_ROOT / "waltz"


def _is_type_checking_guard(node: ast.AST) -> bool:
    if not isinstance(node, ast.If):
        return False
    test = node.test
    return (isinstance(test, ast.Name) and test.id == "TYPE_CHECKING") or (
        isinstance(test, ast.Attribute) and test.attr == "TYPE_CHECKING"
    )


def _module_name_for_path(path: Path, repo_root: Path) -> str:
    rel_parts = path.relative_to(repo_root).with_suffix("").parts
    if rel_parts[-1] == "__init__":
        return ".".join(rel_parts[:-1])
    return ".".join(rel_parts)


def _collect_runtime_imports(
    tree: ast.AST,
    module_name: str,
    *,
    is_package: bool,
    known_modules: set[str],
) -> set[str]:
    edges: set[str] = set()

    def _visit(node: ast.AST) -> None:
        if _is_type_checking_guard(node):
            assert isinstance(node, ast.If)
            for child in node.orelse:
                _visit(child)
            return
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name in known_modules:
                    edges.add(alias.name)
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level > 0:
                parts = module_name.split(".") if is_package else module_name.split(".")[:-1]
                prefix = parts[: max(0, len(parts) - (node.level - 1))]
                full = ".".join([*prefix, base] if base else prefix)
            else:
                full = base
            matched_submodule = False
            all_submodules = bool(node.names)
            for alias in node.names:
                sub = f"{full}.{alias.name}" if full else alias.name
                if alias.name != "*" and sub in known_modules:
                    edges.add(sub)
                    matched_submodule = True
                else:
                    all_submodules = False
            if full in known_modules and (not matched_submodule or not all_submodules):
                edges.add(full)
        for child in ast.iter_child_nodes(node):
            _visit(child)

    _visit(tree)
    # Include implicit Python runtime initialization of non-ancestor parent packages.
    parent_edges: set[str] = set()
    for dep in edges:
        parts = dep.split(".")
        for depth in range(1, len(parts)):
            ancestor = ".".join(parts[:depth])
            if (
                ancestor in known_modules
                and ancestor != module_name
                and not module_name.startswith(f"{ancestor}.")
            ):
                parent_edges.add(ancestor)
    edges.update(parent_edges)
    edges.discard(module_name)
    return edges


def _build_import_graph(package_root: Path, repo_root: Path) -> dict[str, set[str]]:
    module_paths: dict[str, Path] = {}
    for path in sorted(package_root.rglob("*.py")):
        module_paths[_module_name_for_path(path, repo_root)] = path

    known_modules = set(module_paths)
    graph: dict[str, set[str]] = {}
    for module_name, path in sorted(module_paths.items()):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        graph[module_name] = _collect_runtime_imports(
            tree,
            module_name,
            is_package=(path.name == "__init__.py"),
            known_modules=known_modules,
        )
    return graph


def _find_cycle_in_scc(graph: dict[str, set[str]], scc: list[str]) -> list[str]:
    scc_set = set(scc)
    start = scc[0]
    path: list[str] = [start]
    visited: set[str] = {start}

    def _dfs(curr: str) -> list[str] | None:
        for nxt in sorted(graph.get(curr, set()) & scc_set):
            if nxt == start:
                return [*path, start]
            if nxt not in visited:
                visited.add(nxt)
                path.append(nxt)
                found = _dfs(nxt)
                if found is not None:
                    return found
                path.pop()
        return None

    cycle = _dfs(start)
    return cycle if cycle is not None else [*scc, start]


def _find_cycle_paths(graph: dict[str, set[str]]) -> list[list[str]]:
    """Return one concrete cycle path per strongly connected component of size > 1."""
    index = 0
    indices: dict[str, int] = {}
    lowlink: dict[str, int] = {}
    stack: list[str] = []
    on_stack: set[str] = set()
    sccs: list[list[str]] = []

    def _strongconnect(node: str) -> None:
        nonlocal index
        indices[node] = lowlink[node] = index
        index += 1
        stack.append(node)
        on_stack.add(node)

        for neighbor in sorted(graph.get(node, set())):
            if neighbor not in indices:
                _strongconnect(neighbor)
                lowlink[node] = min(lowlink[node], lowlink[neighbor])
            elif neighbor in on_stack:
                lowlink[node] = min(lowlink[node], indices[neighbor])

        if lowlink[node] == indices[node]:
            scc: list[str] = []
            while True:
                member = stack.pop()
                on_stack.remove(member)
                scc.append(member)
                if member == node:
                    break
            if len(scc) > 1:
                sccs.append(sorted(scc))

    for node in sorted(graph):
        if node not in indices:
            _strongconnect(node)

    return [_find_cycle_in_scc(graph, scc) for scc in sccs]


def test_waltz_runtime_import_graph_is_acyclic() -> None:
    graph = _build_import_graph(_WALTZ_ROOT, _REPO_ROOT)
    assert "waltz.kernel.briefing" in graph
    assert "waltz.kernel.payload" in graph
    assert "waltz.kernel.triage" in graph

    cycles = _find_cycle_paths(graph)
    if cycles:
        formatted = "\n".join(" -> ".join(cycle) for cycle in cycles)
        raise AssertionError(f"Runtime circular imports detected under waltz/:\n{formatted}")


def test_cycle_detector_catches_synthetic_cycle_and_ignores_type_checking(tmp_path: Path) -> None:
    pkg = tmp_path / "sample_pkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "a.py").write_text("from sample_pkg import b\n", encoding="utf-8")
    (pkg / "b.py").write_text(
        "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    from sample_pkg import a\n",
        encoding="utf-8",
    )

    acyclic_graph = _build_import_graph(pkg, tmp_path)
    assert _find_cycle_paths(acyclic_graph) == []

    (pkg / "b.py").write_text("from . import c\n", encoding="utf-8")
    (pkg / "c.py").write_text("import sample_pkg.a\n", encoding="utf-8")

    cyclic_graph = _build_import_graph(pkg, tmp_path)
    cycles = _find_cycle_paths(cyclic_graph)
    assert cycles == [["sample_pkg.a", "sample_pkg.b", "sample_pkg.c", "sample_pkg.a"]]


def test_cycle_detector_catches_cross_package_init_cycle(tmp_path: Path) -> None:
    root = tmp_path / "demo"
    (root / "pkg_a").mkdir(parents=True)
    (root / "pkg_b").mkdir(parents=True)
    (root / "__init__.py").write_text("", encoding="utf-8")
    (root / "pkg_a" / "__init__.py").write_text("from demo.pkg_a.mod import X\n", encoding="utf-8")
    (root / "pkg_a" / "mod.py").write_text(
        "from demo.pkg_b.leaf import Y\nX = Y\n", encoding="utf-8"
    )
    (root / "pkg_b" / "__init__.py").write_text("from demo.pkg_a.mod import X\n", encoding="utf-8")
    (root / "pkg_b" / "leaf.py").write_text("Y = 1\n", encoding="utf-8")

    graph = _build_import_graph(root, tmp_path)
    cycles = _find_cycle_paths(graph)
    assert cycles == [["demo.pkg_a", "demo.pkg_a.mod", "demo.pkg_b", "demo.pkg_a"]]


_FORBIDDEN_KERNEL_IMPORT_PREFIXES = (
    "waltz.sources",
    "waltz.hermes_adapter",
    "hermes_cli",
    "gateway",
)


def _matches_forbidden_prefix(module_name: str, prefixes: tuple[str, ...]) -> bool:
    return any(module_name == prefix or module_name.startswith(f"{prefix}.") for prefix in prefixes)


def test_kernel_modules_forbid_outer_layer_imports() -> None:
    """Enforce that waltz/kernel/**/*.py never imports sources, adapter, or Hermes core."""
    kernel_root = _WALTZ_ROOT / "kernel"
    violations: list[str] = []
    for path in sorted(kernel_root.rglob("*.py")):
        rel = path.relative_to(_REPO_ROOT)
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if _matches_forbidden_prefix(alias.name, _FORBIDDEN_KERNEL_IMPORT_PREFIXES):
                        violations.append(f"{rel}:{node.lineno} imports {alias.name}")
            elif (
                isinstance(node, ast.ImportFrom)
                and node.level == 0
                and node.module
                and _matches_forbidden_prefix(node.module, _FORBIDDEN_KERNEL_IMPORT_PREFIXES)
            ):
                violations.append(f"{rel}:{node.lineno} imports from {node.module}")
    assert not violations, "Forbidden imports detected in waltz/kernel/:\n" + "\n".join(violations)
