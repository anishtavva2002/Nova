"""Per-action text formatters for execution reports (keyed by action, not by guessing data keys)."""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

Formatter = Callable[[dict[str, Any]], list[str]]


def _system_info(data: dict[str, Any]) -> list[str]:
    return [f"{key}: {value}" for key, value in data.items()]


def _files_list(data: dict[str, Any]) -> list[str]:
    return [f"{'📁' if item['type'] == 'directory' else '📄'} {item['name']}" for item in data["entries"]]


def _files_find(data: dict[str, Any]) -> list[str]:
    lines = list(data["matches"])
    if data.get("truncated"):
        lines.append("Result limit reached.")
    return lines


def _project_inspect(data: dict[str, Any]) -> list[str]:
    lines = [
        f"Files: {data['file_count']}",
        "Extensions: " + ", ".join(f"{k}={v}" for k, v in data["extensions"].items()),
        "Sample: " + ", ".join(data["sample_files"]),
    ]
    if data["git_status"] is not None:
        lines.append("Git status: " + (data["git_status"] or "clean"))
    lines.append("Project code was not executed or modified.")
    return lines


def _symbol_line(item: dict[str, Any]) -> str:
    return f"{item['file']}:{item['line']} {item['kind']} {item['qualname']}"


def _developer_index(data: dict[str, Any]) -> list[str]:
    lines = [f"Python modules: {data['python_file_count']}; symbols: {data['symbol_count']}"]
    lines.extend(_symbol_line(item) for item in data["symbols"][:40])
    if data.get("truncated"):
        lines.append("Index limit reached (500 Python files).")
    if data.get("parse_issues"):
        lines.append(f"Files with parse/size issues: {len(data['parse_issues'])}")
    return lines


def _developer_symbols(data: dict[str, Any]) -> list[str]:
    lines = [_symbol_line(item) for item in data["matches"]]
    if data.get("truncated"):
        lines.append("Result limit reached.")
    return lines


def _developer_explain(data: dict[str, Any]) -> list[str]:
    return [
        "Project markers: " + (", ".join(data["project_markers"]) or "none detected"),
        "Entrypoints: " + (", ".join(data["entrypoint_candidates"]) or "none detected"),
        "Top-level directories: " + (", ".join(data["top_level_directories"]) or "none detected"),
        "Classes: " + (", ".join(item["qualname"] for item in data["classes"]) or "none detected"),
        "Top-level functions: " + (", ".join(item["name"] for item in data["top_level_functions"]) or "none detected"),
        data["note"],
    ]


def _command_text(command: Any) -> str:
    return " ".join(command) if isinstance(command, list) else str(command)


def _tests_preview(data: dict[str, Any]) -> list[str]:
    lines = ["Command: " + _command_text(data["command"])]
    if "warning" in data:
        lines.append(data["warning"])
    lines.append(f"Execution performed: {data['execution_performed']}")
    return lines


def _tests_run(data: dict[str, Any]) -> list[str]:
    lines: list[str] = []
    if "command" in data:
        lines.append("Command: " + _command_text(data["command"]))
    lines.append(f"Execution performed: {data.get('execution_performed', True)}")
    if "exit_code" in data:
        lines.append(f"Exit code: {data['exit_code']}")
    lines.append(data.get("output", "") or "(No test output)")
    if data.get("output_truncated"):
        lines.append("Test output truncated.")
    if data.get("timed_out"):
        lines.append("Test process timed out; inspect the output above.")
    return lines


def _graph_status(data: dict[str, Any]) -> list[str]:
    return [f"Backend: {data['backend']}"]


def _graph_rebuild(data: dict[str, Any]) -> list[str]:
    lines = [f"Nodes: {data['nodes']}; relationships: {data['relationships']}",
             "Source of truth is unchanged; the graph is derived and can be rebuilt at any time.",
             "No project code was executed."]
    if data.get("truncated"):
        lines.append("Index limit reached (500 Python files); the graph is partial.")
    return lines


def _graph_stats(data: dict[str, Any]) -> list[str]:
    return (["Nodes: " + (", ".join(f"{r['label']}={r['count']}" for r in data["nodes"]) or "none (run graph rebuild)")]
            + ["Relationships: " + (", ".join(f"{r['type']}={r['count']}" for r in data["relationships"]) or "none")])


def _graph_defines(data: dict[str, Any]) -> list[str]:
    return [f"{row['kind']} {row['qualname']} (line {row['line']})" for row in data["rows"]]


def _graph_impact(data: dict[str, Any]) -> list[str]:
    return [row["path"] for row in data["rows"]]


FORMATTERS: dict[str, Formatter] = {
    "graph.status": _graph_status,
    "graph.rebuild": _graph_rebuild,
    "graph.stats": _graph_stats,
    "graph.defines": _graph_defines,
    "graph.impact": _graph_impact,
    "system.info": _system_info,
    "files.list": _files_list,
    "files.find": _files_find,
    "project.inspect": _project_inspect,
    "developer.index": _developer_index,
    "developer.symbols": _developer_symbols,
    "developer.explain": _developer_explain,
    "tests.preview": _tests_preview,
    "tests.run": _tests_run,
}
