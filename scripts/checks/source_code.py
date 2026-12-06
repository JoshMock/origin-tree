"""Gates about source text: endpoints, SQL interpolation, and print discipline."""

from __future__ import annotations

import ast
import re

from . import PRINT_ALLOWED, ROOT, Failure, _source_files


def check_no_hardcoded_endpoints() -> None:
    """Source endpoints live in manifests, never in code.

    This is the whole point of the manifest layer: adding a source is a YAML file, not
    a code change, and a URL in a module is where that quietly stops being true.

    A URL in code is not always an endpoint. XML namespace identifiers are fixed by the
    standard they belong to and are never fetched, so a source manifest cannot hold them.
    Those lines carry an ``ENDPOINT_EXEMPT: <reason>`` marker. The reason is required
    because the marker is the one way past this check, and an unexplained one is how the
    check stops being true.
    """
    pattern = re.compile(r"https?://")
    for path in _source_files():
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            stripped = line.lstrip()
            if stripped.startswith("#"):
                continue
            if not pattern.search(line):
                continue
            marker = "ENDPOINT_EXEMPT:"
            if marker in line and line.split(marker, 1)[1].strip():
                continue
            raise Failure(
                f"{path.relative_to(ROOT)}:{lineno}: URL in source code. "
                "Endpoints belong in the source manifest under sources/. A fixed "
                "namespace URI is exempt with a trailing ``ENDPOINT_EXEMPT: <reason>``."
            )


def check_parameterized_sql() -> None:
    """No f-string or .format() reaches SQL unless marked as schema-sourced.

    The mechanical check must catch both direct interpolation at the execute()
    call site AND interpolation into a local variable that later reaches execute.
    A regex that only looks at the call site misses the second case, which is
    how package.py's schema-sourced identifiers (table names, column names)
    reached execute through a variable and defeated the old regex.

    Schema-sourced identifiers are safe because they come from the canonical
    models, not user input. But the check cannot tell the difference without
    a marker, so the marker is required: a comment ``# SQL_SCHEMA_IDENTIFIERS:
    <reason>`` on the line before the f-string or .format() call. Without the
    marker, the check fails and names the file, line, and fix.
    """
    import ast

    sql_keywords = {"SELECT", "INSERT", "UPDATE", "DELETE", "FROM", "WHERE", "INTO", "VALUES"}

    def _looks_like_sql(node: ast.expr) -> bool:
        """True when the expression contains SQL keywords (case-insensitive)."""
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return any(kw in node.value.upper() for kw in sql_keywords)
        if isinstance(node, ast.JoinedStr):  # f-string
            for value in node.values:
                if (
                    isinstance(value, ast.Constant)
                    and isinstance(value.value, str)
                    and any(kw in value.value.upper() for kw in sql_keywords)
                ):
                    return True
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "format"
            and node.args
            and isinstance(node.func.value, ast.Constant)
            and isinstance(node.func.value.value, str)
        ):
            return any(kw in node.func.value.value.upper() for kw in sql_keywords)
        return False

    def _is_interpolated(node: ast.expr) -> bool:
        """True when the expression is an f-string or .format() call."""
        if isinstance(node, ast.JoinedStr):
            return True
        return bool(
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "format"
        )

    def _has_schema_marker(source_lines: list[str], lineno: int) -> bool:
        """True when a marker comment precedes the f-string, possibly across
        a multi-line call like ``conn.execute(\\n    f'...')``."""
        # Walk back from the f-string's line looking for the marker, skipping
        # blank lines and opening call syntax (e.g. ``conn.execute(``).
        i = lineno - 2  # 0-indexed line before the f-string
        while i >= 0:
            stripped = source_lines[i].strip()
            if stripped.startswith("# SQL_SCHEMA_IDENTIFIERS:"):
                return True
            if not stripped or stripped.endswith("(") or stripped.endswith(","):
                i -= 1
                continue
            # Hit a non-blank, non-opening line that isn't the marker: stop.
            return False
        return False

    for path in _source_files():
        source = path.read_text(encoding="utf-8")
        source_lines = source.splitlines()
        try:
            tree = ast.parse(source)
        except SyntaxError:
            continue

        # Track assignments: variable name -> (node, lineno) for f-strings/format calls
        sql_vars: dict[str, tuple[ast.expr, int]] = {}

        for node in ast.walk(tree):
            # Catch direct f-strings or .format() at execute() call site
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "execute"
                and node.args
                and _looks_like_sql(node.args[0])
                and _is_interpolated(node.args[0])
                and not _has_schema_marker(source_lines, node.args[0].lineno)
            ):
                raise Failure(
                    f"{path.relative_to(ROOT)}:{node.args[0].lineno}: interpolated SQL. "
                    "Use a parameterized query: conn.execute('... WHERE id = ?', [value]). "
                    "If the interpolation uses schema-sourced identifiers (table/column names), "
                    "add a comment '# SQL_SCHEMA_IDENTIFIERS: <reason>' on the line before."
                )

            # Track assignments of f-strings or .format() calls to variables
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    if (
                        isinstance(target, ast.Name)
                        and _looks_like_sql(node.value)
                        and _is_interpolated(node.value)
                    ):
                        sql_vars[target.id] = (node.value, node.lineno)

            # Catch variables that reach execute()
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "execute"
                and node.args
                and isinstance(node.args[0], ast.Name)
            ):
                var_name = node.args[0].id
                if var_name in sql_vars:
                    _, sql_lineno = sql_vars[var_name]
                    if not _has_schema_marker(source_lines, sql_lineno):
                        raise Failure(
                            f"{path.relative_to(ROOT)}:{sql_lineno}: interpolated SQL "
                            f"(reaches execute via variable {var_name!r} at line {node.lineno}). "
                            "Use a parameterized query: conn.execute('... WHERE id = ?', [value]). "
                            "If the interpolation uses schema-sourced identifiers (table/column names), "
                            "add a comment '# SQL_SCHEMA_IDENTIFIERS: <reason>' on the line before the f-string."
                        )


def check_print_discipline() -> None:
    """Library modules do not print; only the CLI does."""
    for path in _source_files():
        if path.name in PRINT_ALLOWED:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "print"
            ):
                raise Failure(
                    f"{path.relative_to(ROOT)}:{node.lineno}: print() in a library module. "
                    "Return the data instead; formatting belongs in cli.py."
                )
