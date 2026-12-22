from __future__ import annotations

import re
import unittest

from _harness import REPO


class ShellLocaleTests(unittest.TestCase):
    def test_bash32_locale_and_local_cross_ref(self) -> None:
        files = [REPO / "jstack"]
        for pattern in ("src/**/*.sh", "patches/**/*.sh", "tests/*.sh", "evals/*.sh", "scripts/*.sh", "examples/**/*.sh"):
            files += sorted(REPO.glob(pattern))
        locale = re.compile(rb"\$[A-Za-z_][A-Za-z0-9_]*[^\x00-\x7F]")
        decl = re.compile(r"^\s*(?:local|declare)\s+(.*)$")
        assign = re.compile(r"(?<![A-Za-z0-9_$])([A-Za-z_][A-Za-z0-9_]*)=(\"(?:[^\"\\]|\\.)*\"|'[^']*'|\S*)")
        bad: list[str] = []
        for path in files:
            if not path.is_file():
                continue
            for num, raw in enumerate(path.read_bytes().split(b"\n"), 1):
                if raw.lstrip().startswith(b"#"):
                    continue
                text = raw.decode("utf-8", "replace")
                problem = "$VAR 紧跟中文标点" if locale.search(raw) else ""
                if m := decl.match(text):
                    names: list[str] = []
                    for a in assign.finditer(m.group(1)):
                        name, rhs = a.group(1), a.group(2)
                        if any(re.search(r"\$\{?" + re.escape(prev) + r"(?![A-Za-z0-9_])", rhs) for prev in names):
                            problem = problem or "local 同一行引用先声明的变量"
                            break
                        names.append(name)
                if problem:
                    bad.append(f"{path.relative_to(REPO)}:{num}: {problem}：{text.strip()}")
        self.assertEqual(bad, [], "\n".join(bad[:20]))
