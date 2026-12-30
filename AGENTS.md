# Coding Rules

1. **No comments in source code or tests.** This includes `#`, `//`, `/* */`, `{/* */}`, section banners, docstrings, and JSDoc. Use descriptive names and precise types to make the code self-explanatory.
2. **No inline diagnostic suppressions.** Do not use `# type: ignore`, `# noqa`, `@ts-ignore`, `oxlint-disable`, or similar directives. Handle missing type information for third-party libraries in the relevant tool's configuration file.
3. **Every `__init__.py` must include `from __future__ import annotations`.**
4. **Use plural table names and matching singular ORM class names.** Use `snake_case` for tables and `PascalCase` for classes, e.g. `config_entries` and `ConfigEntry`.
