# Coding Rules

1. **No comments in source code or tests.** This includes `#`, `//`, `/* */`, `{/* */}`, section banners, docstrings, and JSDoc. Use descriptive names and precise types to make the code self-explanatory.
2. **No inline diagnostic suppressions.** Do not use `# type: ignore`, `# noqa`, `@ts-ignore`, `oxlint-disable`, or similar directives. Handle missing type information for third-party libraries in the relevant tool's configuration file.
3. **Every `__init__.py` must include `from __future__ import annotations`.**
4. **Use plural table names and matching singular ORM class names.** Use `snake_case` for tables and `PascalCase` for classes.
5. **Name packages and modules by what they represent.** Use singular names for functional areas, business domains, and single responsibilities. Use plural names for collections of related items. Mirror the source package hierarchy in the test directories.
6. **Reserve `__all__` for the package's public API.** List only symbols intended for use outside the package. Omit classes used only within the package. Never include subpackages in `__all__`.
7. **Test observable behavior, not implementation details.** Prefer public APIs over assertions on private attributes or internal calls. Test invalid types only when runtime validation is part of the public contract.
