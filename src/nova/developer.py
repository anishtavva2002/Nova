"""Bounded, read-only repository indexing and Python AST navigation."""
from __future__ import annotations

import ast
import os
from pathlib import Path
from typing import Any


class RepositoryIndexer:
    """Indexes Python source metadata without importing or executing project code."""

    SKIP_DIRS = {
        ".git", ".hg", ".svn", ".venv", "venv", "env", "__pycache__",
        "node_modules", ".mypy_cache", ".pytest_cache", ".ruff_cache",
        ".tox", "dist", "build", ".idea", ".vscode", ".nova", "site-packages",
    }
    MAX_FILES = 500
    MAX_FILE_BYTES = 1_000_000

    MAX_IMPORTS = 20000

    def index(self, directory: str | Path, include_graph_data: bool = False) -> dict[str, Any]:
        root = self._root(directory)
        python_files: list[Path] = []
        for current, dirs, names in os.walk(root, followlinks=False):
            dirs[:] = [
                name for name in dirs
                if name not in self.SKIP_DIRS and not name.startswith(".")
                and not (Path(current) / name).is_symlink()
            ]
            for name in sorted(names):
                candidate = Path(current) / name
                if name.endswith(".py") and not candidate.is_symlink():
                    python_files.append(candidate)
                    if len(python_files) >= self.MAX_FILES:
                        break
            if len(python_files) >= self.MAX_FILES:
                break

        symbols: list[dict[str, Any]] = []
        imports: list[dict[str, Any]] = []
        modules: list[str] = []
        parse_errors: list[str] = []
        for path in python_files:
            relative = path.relative_to(root).as_posix()
            modules.append(relative)
            try:
                if path.stat().st_size > self.MAX_FILE_BYTES:
                    parse_errors.append(f"{relative}: skipped (file exceeds 1 MB)")
                    continue
                source = path.read_text(encoding="utf-8-sig")
                tree = ast.parse(source, filename=relative)
                symbols.extend(self._symbols(tree, relative))
                if include_graph_data and len(imports) < self.MAX_IMPORTS:
                    imports.extend(self._imports(tree, relative))
            except (OSError, UnicodeError, SyntaxError) as exc:
                parse_errors.append(f"{relative}: {type(exc).__name__}")

        result = {
            "root": str(root),
            "python_file_count": len(python_files),
            "truncated": len(python_files) >= self.MAX_FILES,
            "modules": modules[:100],
            "module_list_truncated": len(modules) > 100,
            "symbol_count": len(symbols),
            "symbols": symbols,
            "parse_issues": parse_errors[:50],
        }
        if include_graph_data:
            result["module_paths"] = modules
            result["imports"] = imports[: self.MAX_IMPORTS]
        return result

    def find_symbol(self, directory: str | Path, name: str) -> dict[str, Any]:
        if not name or len(name) > 120:
            raise ValueError("Provide a symbol name of 1–120 characters.")
        indexed = self.index(directory)
        matches = [
            symbol for symbol in indexed["symbols"]
            if symbol["name"].casefold() == name.casefold()
        ]
        return {
            "root": indexed["root"], "query": name, "matches": matches[:100],
            "truncated": len(matches) > 100,
            "indexed_symbol_count": indexed["symbol_count"],
        }

    def explain(self, directory: str | Path) -> dict[str, Any]:
        indexed = self.index(directory)
        root = Path(indexed["root"])
        markers = [
            name for name in ("pyproject.toml", "requirements.txt", "setup.py",
                              "package.json", "Cargo.toml", "go.mod", "README.md")
            if (root / name).is_file()
        ]
        entrypoints = [
            item for item in indexed["modules"]
            if Path(item).name in {"__main__.py", "main.py", "app.py"}
        ]
        classes = [
            item for item in indexed["symbols"] if item["kind"] == "class"
        ][:30]
        functions = [
            item for item in indexed["symbols"]
            if item["kind"] == "function" and item["qualname"] == item["name"]
        ][:30]
        top_dirs = sorted({
            Path(item).parts[0] for item in indexed["modules"]
            if len(Path(item).parts) > 1
        })
        return {
            "root": indexed["root"],
            "python_file_count": indexed["python_file_count"],
            "symbol_count": indexed["symbol_count"],
            "project_markers": markers,
            "top_level_directories": top_dirs,
            "entrypoint_candidates": entrypoints,
            "classes": classes,
            "top_level_functions": functions,
            "parse_issue_count": len(indexed["parse_issues"]),
            "truncated": indexed["truncated"],
            "note": "Architecture summary is inferred from filenames and Python AST metadata; no project code was imported or executed.",
        }

    @staticmethod
    def _root(directory: str | Path) -> Path:
        root = Path(directory).expanduser().resolve()
        if not root.exists() or not root.is_dir():
            raise ValueError(f"Expected an existing project directory: {root}")
        return root

    @staticmethod
    def _imports(tree: ast.AST, relative: str) -> list[dict[str, Any]]:
        found: list[dict[str, Any]] = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                found.extend({"file": relative, "module": alias.name, "names": [], "level": 0}
                             for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                found.append({"file": relative, "module": node.module or "",
                              "names": [alias.name for alias in node.names], "level": node.level})
        return found

    @staticmethod
    def _symbols(tree: ast.AST, relative: str) -> list[dict[str, Any]]:
        found: list[dict[str, Any]] = []

        def visit(node: ast.AST, parents: tuple[str, ...] = ()) -> None:
            for child in ast.iter_child_nodes(node):
                if isinstance(child, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                    kind = "class" if isinstance(child, ast.ClassDef) else "function"
                    qualname = ".".join((*parents, child.name))
                    found.append({
                        "name": child.name, "qualname": qualname, "kind": kind,
                        "file": relative, "line": child.lineno,
                        "async": isinstance(child, ast.AsyncFunctionDef),
                    })
                    visit(child, (*parents, child.name))
                else:
                    visit(child, parents)

        visit(tree)
        return found


def preview_pytest(directory: str | Path) -> dict[str, Any]:
    root = RepositoryIndexer._root(directory)
    has_tests = (root / "tests").is_dir() or any(root.glob("test_*.py"))
    if not has_tests:
        raise ValueError("No conventional tests/ directory or root test_*.py files were found.")
    return {
        "root": str(root),
        "command": "python -m pytest -q",
        "timeout_seconds": 60,
        "warning": "Tests execute project code. Review the repository and explicitly approve before running.",
        "execution_performed": False,
    }
