#!/usr/bin/env bash
set -euo pipefail

repo_root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)
exec python3 -I - "$repo_root" <<'PY'
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


repo_root = Path(sys.argv[1]).resolve()
failures: list[str] = []
route_begin = b"<!-- BEGIN jstack:route -->"
route_end = b"<!-- END jstack:route -->"
route_skill = b".jstack/vendor/plugins/flow/skills/route/SKILL.md"
pi_delegation_package = "npm:@tintinweb/pi-subagents"


def check(label: str, condition: bool, detail: str = "") -> None:
    if condition:
        print(f"ok - {label}")
    else:
        failures.append(label)
        print(f"not ok - {label}" + (f": {detail}" if detail else ""))


def run(
    args: list[str],
    *,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
    input_text: str | None = None,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        args,
        cwd=cwd,
        env=env,
        input=input_text,
        text=True,
        capture_output=True,
        check=False,
    )


def route_guidance(content: bytes) -> bytes:
    start = content.find(route_begin)
    end = content.find(route_end, start + len(route_begin))
    if start < 0 or end < 0:
        return b""
    return content[start + len(route_begin):end].strip(b"\r\n")


def codex_override_warning(stderr: str, repo: Path) -> bool:
    fallback = route_skill.decode()
    warning = stderr.casefold()
    return (
        "agents.override.md" in warning
        and fallback in stderr
        and (repo / fallback).is_file()
    )


with tempfile.TemporaryDirectory(prefix="jstack project clone ") as temporary:
    temp = Path(temporary)
    home = temp / "empty home"
    source = temp / "source checkout"
    aside = temp / "original checkout moved aside"
    clone = temp / "clean clone with spaces"
    fake_bin = temp / "fake harness commands"
    home.mkdir()
    source.mkdir()
    fake_bin.mkdir()

    fake_harness = fake_bin / "harness"
    fake_harness.write_text(
        '#!/bin/sh\nprintf "%s\\n" "$0" >>"$HARNESS_CALLS"\nexit 97\n',
        encoding="utf-8",
    )
    fake_harness.chmod(0o755)
    for name in ("claude", "pi", "omp", "cursor", "codex", "gbrain"):
        (fake_bin / name).symlink_to(fake_harness)

    env = os.environ.copy()
    env.update(
        {
            "HOME": str(home),
            "PATH": f"{fake_bin}{os.pathsep}{env['PATH']}",
            "HARNESS_CALLS": str(temp / "harness-calls.txt"),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_AUTHOR_NAME": "jstack regression",
            "GIT_AUTHOR_EMAIL": "jstack-regression@example.invalid",
            "GIT_COMMITTER_NAME": "jstack regression",
            "GIT_COMMITTER_EMAIL": "jstack-regression@example.invalid",
        }
    )

    init = run(["git", "init", "-q", str(source)], env=env)
    check("initialize isolated source repository", init.returncode == 0, init.stderr)
    (source / ".jstack").mkdir()
    (source / ".jstack/config.json").write_text('{"must_stop_enabled": true}\n', encoding="utf-8")
    (source / "AGENTS.override.md").write_text(
        "# Codex project override\n\nKeep this local instruction.\n",
        encoding="utf-8",
    )
    install = run(
        [
            str(repo_root / "jstack"),
            "install",
            "--all",
            "--scope",
            "project",
            "--repo",
            str(source),
        ],
        cwd=repo_root,
        env=env,
    )
    check("generate all project harness projections", install.returncode == 0, install.stderr)
    check("show optional memory setup and wiring check", "接入 gbrain 项目记忆" in install.stdout
          and "gbrain doctor --only harness_wiring" in install.stdout)
    check("installer never invokes a harness or gbrain", not (temp / "harness-calls.txt").exists())
    check(
        "install warns when Codex has a non-empty override",
        codex_override_warning(install.stderr, source),
        install.stderr,
    )
    doctor = run(
        [str(repo_root / "jstack"), "doctor", "--repo", str(source)],
        cwd=repo_root,
        env=env,
    )
    check(
        "doctor warns when Codex has a non-empty override",
        doctor.returncode == 0 and codex_override_warning(doctor.stderr, source),
        doctor.stderr,
    )

    for label, harness, override in (("unselected", "pi", "# Local override"), ("blank", "codex", " \r\n")):
        other = temp / label
        other.mkdir()
        (other / "AGENTS.override.md").write_text(override, encoding="utf-8")
        for args in (["install", "--scope", "project", "--harnesses", harness], ["doctor"]):
            result = run([str(repo_root / "jstack"), *args, "--repo", str(other)], env=env)
            check(f"{args[0]} skips override notice for {label} project", result.returncode == 0
                  and "AGENTS.override.md" not in result.stderr, result.stderr)

    # Codex reads the target, so a dangling link and a whitespace-only target do not shadow AGENTS.md.
    (other / "AGENTS.override.md").unlink()
    (other / "AGENTS.override.md").symlink_to("instructions.md")
    for contents, expected_notice in ((None, False), (" \n", False), ("Use my instructions", True)):
        if contents is not None:
            (other / "instructions.md").write_text(contents, encoding="utf-8")
        result = run([str(repo_root / "jstack"), "doctor", "--repo", str(other)], env=env)
        check(f"doctor checks override link target {contents!r}", result.returncode == 0
              and ("AGENTS.override.md" in result.stderr) == expected_notice, result.stderr)

    if install.returncode == 0:
        tracked_vendor = run(["git", "ls-files", ".jstack/vendor"], cwd=source, env=env)
        staged = run(["git", "add", "-A"], cwd=source, env=env)
        tracked_vendor_after_add = run(["git", "ls-files", ".jstack/vendor"], cwd=source, env=env)
        committed = run(["git", "commit", "-qm", "install jstack project projection"], cwd=source, env=env)
        check("default cas mode excludes vendor from git index",
              tracked_vendor.returncode == 0 and not tracked_vendor.stdout.strip()
              and tracked_vendor_after_add.returncode == 0 and not tracked_vendor_after_add.stdout.strip(),
              tracked_vendor_after_add.stdout)
        check("stage and commit throwaway fixture", staged.returncode == 0 and committed.returncode == 0,
              staged.stderr + committed.stderr)

        cloned = run(["git", "clone", "-q", str(source), str(clone)], env=env)
        check("clone committed fixture into path with spaces", cloned.returncode == 0, cloned.stderr)

        if cloned.returncode == 0:
            clone = clone.resolve()
            shutil.move(source, aside)
            check("cold clone does not contain unhydrated vendor", not (clone / ".jstack/vendor").exists())
            cold_doc = run([str(repo_root / "jstack"), "doctor", "--repo", str(clone)], env=env)
            check("doctor on cold clone reports jstack hydrate hint",
                  cold_doc.returncode != 0 and "jstack hydrate" in cold_doc.stderr,
                  cold_doc.stderr)
            hydrated = run([str(repo_root / "jstack"), "hydrate", "--repo", str(clone)], env=env)
            hydrated_doc = run([str(repo_root / "jstack"), "doctor", "--repo", str(clone)], env=env)
            clone_status = run(["git", "-C", str(clone), "status", "--porcelain"], env=env)
            check("jstack hydrate restores read-only vendor in cold clone cleanly",
                  hydrated.returncode == 0 and hydrated_doc.returncode == 0
                  and (clone / ".jstack/vendor/plugins/flow/skills/route/SKILL.md").is_file()
                  and not clone_status.stdout.strip(),
                  hydrated.stderr + hydrated_doc.stderr + clone_status.stdout)
            skills_dir = clone / ".agents/skills"
            actual_skills = {path.name for path in skills_dir.iterdir()} if skills_dir.is_dir() else set()
            check("default minimal clone retains only route entry skill", actual_skills == {"route"},
                  f"found {sorted(actual_skills)}")
            check(
                "entry skill links resolve inside clone",
                (skills_dir / "route" / "SKILL.md").is_file()
                and (skills_dir / "route").resolve().is_relative_to(clone),
            )

            expected_full = {
                "route",
                "archive",
                "poteto-mode",
                "grill-with-docs",
                "to-spec",
                "to-tickets",
                "wayfinder",
                "handoff",
                "setup-matt-pocock-skills",
            }
            full_res = run(
                [str(repo_root / "jstack"), "install", "--scope", "project", "--entry-mode", "full", "--harnesses", "codex", "--repo", str(other)],
                env=env,
            )
            other_skills = other / ".agents/skills"
            actual_full = {path.name for path in other_skills.iterdir()} if other_skills.is_dir() else set()
            check(
                "explicit --entry-mode full installs all nine entry skills inside repo",
                full_res.returncode == 0
                and actual_full == expected_full
                and all(
                    (other_skills / skill / "SKILL.md").is_file()
                    and (other_skills / skill).resolve().is_relative_to(other.resolve())
                    for skill in expected_full
                ),
                f"rc={full_res.returncode}, skills={sorted(actual_full)}, err={full_res.stderr}",
            )

            locate = run(["bash", str(skills_dir / "route/locate.sh")], cwd=clone, env=env)
            located_paths = [
                Path(line.split("\t", 1)[1]).resolve()
                for line in locate.stdout.splitlines()
                if "\t" in line
            ]
            check("route locate succeeds from moved clone", locate.returncode == 0, locate.stderr)
            check(
                "all located providers resolve inside clone",
                bool(located_paths) and all(path.is_relative_to(clone) for path in located_paths),
                f"found paths outside clone: {[str(path) for path in located_paths if not path.is_relative_to(clone)]}",
            )

            agents = clone / "AGENTS.md"
            claude_rule = clone / ".claude/rules/jstack-route.md"
            agents_bytes = agents.read_bytes() if agents.is_file() else b""
            claude_bytes = claude_rule.read_bytes() if claude_rule.is_file() else b""
            shared_guidance = route_guidance(agents_bytes)
            claude_guidance = claude_bytes.strip(b"\r\n")
            guidance_lower = shared_guidance.lower()
            check(
                "shared and Claude startup guidance use the same copy",
                shared_guidance
                and shared_guidance == claude_guidance
                and not (clone / "CLAUDE.md").exists(),
            )
            check(
                "startup guidance points to the project-local route skill",
                route_skill in shared_guidance and route_skill in claude_guidance,
            )
            check(
                "startup guidance skips ordinary conversation and explicit other entry points",
                b"ordinary conversation" in guidance_lower
                and b"skip" in guidance_lower
                and any(
                    phrase in guidance_lower
                    for phrase in (
                        b"another workflow entry",
                        b"another entry point",
                        b"another skill",
                        b"other workflow entry",
                        b"other entry point",
                        b"other skill",
                        b"different workflow",
                        b"different entry",
                        b"different skill",
                    )
                ),
            )
            check(
                "startup guidance has no slash-command menu",
                re.search(
                    rb"(?<![A-Za-z0-9_./])/(?:flow:[a-z-]+|skill:[a-z-]+|route|skills)"
                    rb"(?![A-Za-z0-9_./:-])",
                    shared_guidance,
                )
                is None,
            )

            settings = clone / ".pi/settings.json"
            settings_text = settings.read_text(encoding="utf-8") if settings.is_file() else ""
            check(
                "default Pi project install has no delegation dependency",
                pi_delegation_package not in settings_text,
                settings_text,
            )

            for harness in ("pi", "omp"):
                extension = clone / f".{harness}/extensions/jstack-flow-gates.ts"
                import_line = next(
                    (line for line in extension.read_text(encoding="utf-8").splitlines()
                     if line.startswith("export { default } from ")),
                    "",
                ) if extension.is_file() else ""
                target = import_line.split('"', 2)[1] if '"' in import_line else ""
                resolved = (extension.parent / target).resolve() if target else None
                check(
                    f"{harness} extension resolves to clone vendor",
                    resolved is not None
                    and resolved.is_relative_to(clone / ".jstack/vendor")
                    and resolved.is_file(),
                    str(resolved),
                )

            for agent_dir in (".agents/agents", ".omp/agents", ".cursor/agents"):
                for name in ("poteto-agent", "comment-sicko"):
                    agent = clone / agent_dir / f"{name}.md"
                    contents = agent.read_text(encoding="utf-8") if agent.is_file() else ""
                    check(
                        f"{agent_dir} {name} agent is installed from project vendor",
                        f"generated by jstack install --scope project; source: pstack/agents/{name}.md"
                        in contents
                        and str(aside) not in contents,
                        str(agent),
                    )

            for name in ("poteto-agent", "comment-sicko"):
                agent = clone / ".codex/agents" / f"{name}.toml"
                contents = agent.read_text(encoding="utf-8") if agent.is_file() else ""
                check(
                    f"Codex {name} agent names clone vendor as its source",
                    f"source: .jstack/vendor/plugins/pstack/agents/{name}.md" in contents,
                    str(agent),
                )

            hooks_file = clone / ".codex/hooks.json"
            hooks = json.loads(hooks_file.read_text(encoding="utf-8")) if hooks_file.is_file() else {}
            command_for = {
                "prompt": hooks.get("hooks", {}).get("UserPromptSubmit", [{}])[0]
                .get("hooks", [{}])[0].get("command", ""),
                "stop": hooks.get("hooks", {}).get("Stop", [{}])[0]
                .get("hooks", [{}])[0].get("command", ""),
            }
            state_dir = temp / "hook state"
            state_dir.mkdir()
            (state_dir / "clone-session").write_text(
                '{"v":2,"path":["execute","verify"],"stage":"execute"}\n',
                encoding="utf-8",
            )
            hook_env = env.copy()
            hook_env["JSTACK_STATE_DIR"] = str(state_dir)
            requests = {
                "prompt": (
                    '{"session_id":"clone-session","turn_id":"prompt-turn",'
                    '"hook_event_name":"UserPromptSubmit"}\n',
                    lambda payload: "hookSpecificOutput" in payload,
                ),
                "stop": (
                    '{"session_id":"clone-session","turn_id":"stop-turn",'
                    '"hook_event_name":"Stop","stop_hook_active":false}\n',
                    lambda payload: payload.get("decision") == "block",
                ),
            }
            for location in (clone, clone / "nested" / "directory"):
                location.mkdir(parents=True, exist_ok=True)
                for hook, (request, accepts) in requests.items():
                    command = command_for[hook]
                    result = run(
                        ["/bin/bash", "-c", command],
                        cwd=location,
                        env=hook_env,
                        input_text=request,
                    )
                    try:
                        payload = json.loads(result.stdout) if result.stdout else {}
                    except json.JSONDecodeError:
                        payload = {}
                    check(
                        f"Codex {hook} command runs from {location.relative_to(clone) or '.'}",
                        result.returncode == 0 and accepts(payload),
                        f"exit={result.returncode}, stdout={result.stdout!r}, stderr={result.stderr!r}",
                    )

            if agents.is_file():
                original = agents.read_bytes()
                user_text = b"# Repository instructions\r\n\r\nKeep the local instructions."
                expected = original.replace(b"\n", b"\r\n") + user_text
                agents.write_bytes(expected)
                cli = [str(repo_root / "jstack")]
                refresh = run([*cli, "refresh", "--repo", str(clone)], env=env)
                check("refresh preserves user bytes and keeps one route block",
                      refresh.returncode == 0 and agents.read_bytes() == expected
                      and expected.count(route_begin) == 1, refresh.stderr)

                expected_guidance = route_guidance(expected)
                modified = expected.replace(expected_guidance, b"Edited route instructions", 1)
                agents.write_bytes(modified)
                for action in (["refresh", "--dry-run"], ["doctor"], ["uninstall", "--scope", "project"]):
                    result = run([*cli, *action, "--repo", str(clone)], env=env)
                    check(f"{action[0]} rejects an edited route block", result.returncode != 0
                          and "JStack 区块已改动" in result.stderr and agents.read_bytes() == modified,
                          result.stderr)
                agents.write_bytes(expected)

                uninstall = [*cli, "uninstall", "--scope", "project", "--repo", str(clone)]
                partial = run([*uninstall, "--harnesses", "claude-code,codex"], env=env)
                check("partial uninstall removes Claude rule and retains shared instructions",
                      partial.returncode == 0 and not claude_rule.exists()
                      and agents.read_bytes() == expected, partial.stderr)
                remaining = run(uninstall, env=env)
                check("final uninstall restores user instructions byte for byte",
                      remaining.returncode == 0 and agents.read_bytes() == user_text,
                      remaining.stderr)

                header = b"\xef\xbb\xbf---\r\ndescription: Local instructions\r\n---\r\n"
                title = b"# Repository instructions"
                long_document = header + b"\r\n" + title + b"\r\n\r\nKeep this instruction." * 2000
                agents.write_bytes(long_document)
                reinstall = run([*cli, "install", "--scope", "project", "--harnesses", "codex",
                                 "--repo", str(clone)], env=env)
                installed = agents.read_bytes() if reinstall.returncode == 0 else b""
                title_at = installed.find(title)
                block_at = installed.find(route_begin)
                body_at = installed.find(b"Keep this instruction.")
                check(
                    "install keeps a leading title before the route block",
                    reinstall.returncode == 0
                    and installed.startswith(header)
                    and title_at >= 0
                    and title_at < block_at < body_at,
                    reinstall.stderr,
                )
                remaining = run(uninstall, env=env)
                check(
                    "uninstall restores a BOM, frontmatter, CRLF, and titled document byte for byte",
                    remaining.returncode == 0 and agents.read_bytes() == long_document,
                    remaining.stderr,
                )

                title_without_newline = header + b"\r\n# Repository instructions"
                agents.write_bytes(title_without_newline)
                reinstall = run([*cli, "install", "--scope", "project", "--harnesses", "codex",
                                 "--repo", str(clone)], env=env)
                installed = agents.read_bytes() if reinstall.returncode == 0 else b""
                check(
                    "install handles a CRLF title with no final newline",
                    reinstall.returncode == 0
                    and installed.startswith(title_without_newline)
                    and route_begin in installed[len(title_without_newline):]
                    and b"\n" not in installed.replace(b"\r\n", b""),
                    reinstall.stderr,
                )
                remaining = run(uninstall, env=env)
                check(
                    "uninstall restores a CRLF title with no final newline byte for byte",
                    remaining.returncode == 0 and agents.read_bytes() == title_without_newline,
                    remaining.stderr,
                )

                for closer in (b"---", b"..."):
                    frontmatter = b"---\ndescription: local\n" + closer
                    agents.write_bytes(frontmatter)
                    add = run([*cli, "install", "--scope", "project", "--harnesses", "codex",
                               "--repo", str(clone)], env=env)
                    check("keep frontmatter ending at EOF", add.returncode == 0 and
                          agents.read_bytes().startswith(frontmatter + b"\n" + route_begin), add.stderr)
                    remove = run(uninstall, env=env)
                    check("restore frontmatter ending at EOF", remove.returncode == 0 and
                          agents.read_bytes() == frontmatter, remove.stderr)

                positioned_document = (
                    header
                    + b"\r\n# Repository instructions\r\n\r\nKeep the original body.\r\n"
                )
                agents.write_bytes(positioned_document)
                reinstall = run([*cli, "install", "--scope", "project", "--harnesses", "codex",
                                 "--repo", str(clone)], env=env)
                installed = agents.read_bytes() if reinstall.returncode == 0 else b""
                block_at = installed.find(route_begin)
                before = installed[:block_at] + b"User preface before the block.\r\n\r\n"
                expected = before + installed[block_at:] + b"User suffix after the block.\r\n"
                agents.write_bytes(expected)
                refresh = run([*cli, "refresh", "--repo", str(clone)], env=env)
                check(
                    "refresh preserves the existing managed block position",
                    reinstall.returncode == 0
                    and block_at > installed.find(b"# Repository instructions")
                    and refresh.returncode == 0
                    and agents.read_bytes() == expected,
                    refresh.stderr,
                )

if failures:
    print(f"\n{len(failures)} project clone regression assertion(s) failed.", file=sys.stderr)
    raise SystemExit(1)
print("\nProject clone regression checks passed.")
PY
