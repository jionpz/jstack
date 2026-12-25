"""Tests for JStack v6 `./jstack stats` rework blame, PR review group split, needs-human median, and offline fallback."""
from __future__ import annotations

import datetime as dt
import json
import sys
import time
import unittest
from pathlib import Path

from _harness import IsolatedEnv, JSTACK, run_cmd


def _iso_utc(ts: int) -> str:
    return dt.datetime.fromtimestamp(ts, tz=dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class StatsV6Tests(unittest.TestCase):
    def setUp(self) -> None:
        self.iso = IsolatedEnv("js-stat6-")
        self.addCleanup(self.iso.cleanup)
        self.repo = self.iso.base / "biz"
        self.repo.mkdir(parents=True)
        run_cmd(["git", "init", "-qb", "main"], cwd=self.repo)
        run_cmd(["git", "config", "user.name", "AliceSensitiveName"], cwd=self.repo)
        run_cmd(["git", "config", "user.email", "alice@example.com"], cwd=self.repo)
        run_cmd(["git", "remote", "add", "origin", "https://github.com/acme/biz.git"], cwd=self.repo)

    def _commit_at(self, ts: int, msg: str, files: dict[str, str]) -> str:
        for rel, content in files.items():
            fp = self.repo / rel
            fp.parent.mkdir(parents=True, exist_ok=True)
            fp.write_text(content, encoding="utf-8")
        run_cmd(["git", "add", "-A"], cwd=self.repo)
        date_str = f"{ts} +0000"
        env = self.iso.env({"GIT_AUTHOR_DATE": date_str, "GIT_COMMITTER_DATE": date_str})
        c = run_cmd(["git", "commit", "-qm", msg], cwd=self.repo, env=env)
        self.assertEqual(c.returncode, 0, c.stderr)
        return run_cmd(["git", "rev-parse", "HEAD"], cwd=self.repo).stdout.strip()

    def test_rework_detection_exclusions_pr_split_needs_human_and_offline_fallback(self) -> None:
        now = int(time.time())
        # Initial scaffold before the 3-week window; place mature commits in week -2 (now - 18d .. now - 16d).
        self._commit_at(now - 25 * 86400, "chore: initial scaffold", {"src/calc.py": "def base():\n    return 1\n"})
        t0 = now - 20 * 86400

        # Commit A (with PR #1, 1 round PASS): adds bug in src/calc.py -> fixed 2 days later => reworked!
        sha_a = self._commit_at(t0 + 2 * 86400, "feat: add discount (#1)", {
            "src/calc.py": "def base():\n    return 1\n\ndef discount(x):\n    return x - 999\n",
        })
        # Commit B (with PR #2, 2 rounds PASS+NOTES): clean code, plus docs/tests/lockfile/migration touched later => NOT reworked!
        sha_b = self._commit_at(t0 + 2 * 86400 + 3600, "feat: add tax (#2)", {
            "src/tax.py": "def tax(x):\n    return x * 2\n",
            "docs/guide.md": "old doc line\n",
            "tests/test_tax.py": "assert 1 == 1\n",
            "package-lock.json": '{"lock": 1}\n',
            "migrations/001.sql": "SELECT 1;\n",
        })
        # Commit C (no PR review line, control group): adds bug in src/ctrl.py -> fixed 1 day later => reworked!
        sha_c = self._commit_at(t0 + 2 * 86400 + 7200, "feat: quick hack (#3)", {
            "src/ctrl.py": "def ctrl():\n    return 1 / 0\n",
        })
        # Fix commit within 7 days fixing Commit A and Commit C, plus modifying Commit B's non-code files.
        sha_fix = self._commit_at(t0 + 4 * 86400, "fix: repair discount and ctrl (#4)", {
            "src/calc.py": "def base():\n    return 1\n\ndef discount(x):\n    return max(0, x - 10)\n",
            "src/ctrl.py": "def ctrl():\n    return 42\n",
            "docs/guide.md": "updated doc line\n",
            "tests/test_tax.py": "assert 2 == 2\n",
            "package-lock.json": '{"lock": 2}\n',
            "migrations/001.sql": "SELECT 2;\n",
        })
        # Commit in the last 7 days (immature window -> "未满 7 天").
        self._commit_at(now - 2 * 86400, "feat: brand new feature (#5)", {
            "src/new.py": "NEW = True\n",
        })

        # 1a. Missing `gh` binary in PATH: 2 metric columns, exit 0.
        for tool in ("bash", "git", "python3", "dirname", "pwd", "mktemp", "rm"):
            real = run_cmd(["which", tool]).stdout.strip()
            if real and not (self.iso.bin_dir / tool).exists():
                (self.iso.bin_dir / tool).symlink_to(real)
        no_gh_env = self.iso.env(inherit_path=False)

        r_off = run_cmd([str(JSTACK), "stats", "--weeks", "3"], cwd=self.repo, env=no_gh_env)
        self.assertEqual(r_off.returncode, 0, r_off.stderr)
        self.assertIn("| 周（UTC） | 合入数 | 返工率 |", r_off.stdout)
        self.assertNotIn("一次过", r_off.stdout)
        self.assertIn("50% (2/4)", r_off.stdout)
        self.assertIn("未满 7 天", r_off.stdout)
        self.assertNotIn("AliceSensitiveName", r_off.stdout)

        # 1b. `gh` present but unauthenticated (`gh auth status` != 0): also 2 metric columns, exit 0.
        self.iso.write_shim("gh", "#!/bin/sh\nexit 1\n")
        r_unauth = run_cmd([str(JSTACK), "stats", "--weeks", "3"], cwd=self.repo, env=no_gh_env)
        self.assertEqual(r_unauth.returncode, 0, r_unauth.stderr)
        self.assertIn("| 周（UTC） | 合入数 | 返工率 |", r_unauth.stdout)
        self.assertNotIn("一次过", r_unauth.stdout)

        r_off_json = json.loads(run_cmd([str(JSTACK), "stats", "--weeks", "3", "--json"], cwd=self.repo, env=no_gh_env).stdout)
        rw_shas = {item["commit"] for item in r_off_json["reworked_commits"]}
        self.assertEqual(rw_shas, {sha_a, sha_c})
        self.assertNotIn(sha_b, rw_shas)
        self.assertNotIn(sha_fix, rw_shas)

        # 2. Connected `gh` shim: splits rework by `复核` line, computes 一次过, 平均轮数, and needs-human median hours.
        prs_payload = [
            {"number": 1, "mergedAt": _iso_utc(t0 + 2 * 86400), "mergeCommit": {"oid": sha_a}, "body": f"验证版本：{sha_a}\n复核：1 轮，PASS，subagent\n"},
            {"number": 2, "mergedAt": _iso_utc(t0 + 2 * 86400 + 3600), "mergeCommit": {"oid": sha_b}, "body": f"验证版本：{sha_b}\n复核：2 轮，PASS+NOTES，subagent\n"},
            {"number": 3, "mergedAt": _iso_utc(t0 + 2 * 86400 + 7200), "mergeCommit": {"oid": sha_c}, "body": "no review metadata\n"},
            {"number": 4, "mergedAt": _iso_utc(t0 + 4 * 86400), "mergeCommit": {"oid": sha_fix}, "body": "no review metadata\n"},
        ]
        nh_t1 = t0 + 3 * 86400
        events_payload = [
            {"event": "labeled", "created_at": _iso_utc(nh_t1), "label": {"name": "needs-human"}, "issue": {"number": 10}},
            {"event": "unlabeled", "created_at": _iso_utc(nh_t1 + 4 * 3600), "label": {"name": "needs-human"}, "issue": {"number": 10}},
            {"event": "labeled", "created_at": _iso_utc(nh_t1 + 3600), "label": {"name": "needs-human"}, "issue": {"number": 11}},
            {"event": "closed", "created_at": _iso_utc(nh_t1 + 9 * 3600), "issue": {"number": 11}},
        ]
        self.iso.write_shim("gh", f"""#!{sys.executable}
import json, sys
args = sys.argv[1:]
if args[:2] == ["auth", "status"]:
    sys.exit(0)
if args[:2] == ["repo", "view"]:
    print(json.dumps({{"nameWithOwner": "acme/biz"}}))
    sys.exit(0)
if args[:2] == ["pr", "list"]:
    print(json.dumps({json.dumps(prs_payload)}))
    sys.exit(0)
if args[:1] == ["api"]:
    if "page=1" in args[1]:
        print(json.dumps({json.dumps(events_payload)}))
    else:
        print("[]")
    sys.exit(0)
sys.exit(1)
""")

        r_on = run_cmd([str(JSTACK), "stats", "--weeks", "3"], cwd=self.repo, env=no_gh_env)
        self.assertEqual(r_on.returncode, 0, r_on.stderr)
        self.assertIn("有复核 50% (1/2) / 无复核 50% (1/2)", r_on.stdout)
        self.assertIn("| 50% (1/2) | 1.5 | 2 次（中位 6.0h） |", r_on.stdout)
        self.assertNotIn("AliceSensitiveName", r_on.stdout)

    def test_non_ascii_paths_sql_hunk_dashes_license_code_backtick_review_and_deep_events(self) -> None:
        now = int(time.time())
        t0 = now - 16 * 86400
        self._commit_at(t0 - 10 * 86400, "init", {
            "业务 模块/订单.py": "x = 1\n",
            "src/license_service.py": "ok = True\n",
            "src/query.sql": "-- header v1\n" + "".join(f"SELECT {i};\n" for i in range(1, 12)),
        })
        sha_cn = self._commit_at(t0, "feat: cn & sql & license (#11)", {
            "业务 模块/订单.py": "x = -1\n",
            "src/license_service.py": "ok = False\n",
            "src/query.sql": "-- header v1\n" + "".join(f"SELECT {i};\n" for i in range(1, 11)) + "SELECT 999;\n",
        })
        sha_fail_pr = self._commit_at(t0 + 1800, "feat: fail review mentioning PASS (#12)", {
            "src/other.py": "y = 2\n",
        })
        sha_fenced_pr = self._commit_at(t0 + 2400, "feat: pr with fenced review template only (#14)", {
            "src/fenced.py": "z = 1\n",
        })
        self._commit_at(t0 + 86400, "修复：修正中文路径、SQL 与 license_service (#13)", {
            "业务 模块/订单.py": "x = 2\n",
            "src/license_service.py": "ok = True\n",
            "src/query.sql": "-- header v2\n" + "".join(f"SELECT {i};\n" for i in range(1, 12)),
            "src/fenced.py": "z = 2\n",
        })

        # Force ANSI colors in global user .gitconfig to verify `stats.py` passes `--no-color` to `git diff`.
        (self.iso.home / ".gitconfig").write_text("[color]\n\tui = always\n\tdiff = always\n", encoding="utf-8")

        for tool in ("bash", "git", "python3", "dirname", "pwd", "mktemp", "rm"):
            real = run_cmd(["which", tool]).stdout.strip()
            if real and not (self.iso.bin_dir / tool).exists():
                (self.iso.bin_dir / tool).symlink_to(real)
        env = self.iso.env(inherit_path=False)

        prs = [
            {"number": 11, "mergedAt": _iso_utc(t0), "mergeCommit": {"oid": sha_cn}, "body": f"```foo``` 报错已修\n\n- `验证版本：{sha_cn}`\n- `复核：1 轮，PASS+NOTES，subagent`\n"},
            {"number": 12, "mergedAt": _iso_utc(t0 + 1800), "mergeCommit": {"oid": sha_fail_pr}, "body": f"验证版本：{sha_fail_pr}\n- **复核**：1 轮，FAIL（未达 PASS），subagent\n"},
            {"number": 14, "mergedAt": _iso_utc(t0 + 2400), "mergeCommit": {"oid": sha_fenced_pr}, "body": "> Example:\n> ```markdown\n> 复核：1 轮，PASS，subagent\n> ```\n- List example:\n    ```markdown\n    复核：1 轮，PASS，subagent\n    ```\nNo actual review ran.\n"},
        ]
        ev_noise = [{"event": "subscribed", "created_at": _iso_utc(now - 3600), "issue": {"number": 99}} for _ in range(100)]
        ev_page5 = [
            {"event": "labeled", "created_at": _iso_utc(t0 + 3600), "label": {"name": "needs-human"}, "issue": {"number": 21}},
            {"event": "unlabeled", "created_at": _iso_utc(t0 + 7200), "label": {"name": "needs-human"}, "issue": {"number": 21}},
        ]
        self.iso.write_shim("gh", f"""#!{sys.executable}
import json, sys
a = sys.argv[1:]
if a[:2] == ["auth", "status"]: sys.exit(0)
if a[:2] == ["repo", "view"]: print('{{"nameWithOwner":"acme/biz"}}'); sys.exit(0)
if a[:2] == ["pr", "list"]: print(json.dumps({json.dumps(prs)})); sys.exit(0)
if a[:1] == ["api"]:
    if "page=5" in a[1]:
        print(json.dumps({json.dumps(ev_page5)}))
    else:
        print(json.dumps({json.dumps(ev_noise)}))
    sys.exit(0)
sys.exit(1)
""")

        rep = json.loads(run_cmd([str(JSTACK), "stats", "--weeks", "3", "--json"], cwd=self.repo, env=env).stdout)
        hits_by_file = {h["file"] for item in rep["reworked_commits"] if item["commit"] == sha_cn for h in item["reworked_by"]}
        self.assertEqual(hits_by_file, {"业务 模块/订单.py", "src/license_service.py", "src/query.sql"})
        target_row = next(r for r in rep["rows"] if r["merged"] > 0)
        self.assertEqual(target_row["rework"], "有复核 50% (1/2) / 无复核 50% (1/2)")
        self.assertEqual(target_row["first_pass"], "50% (1/2)")
        self.assertEqual(target_row["needs_human"], "1 次（中位 1.0h）")

        # Running `./jstack stats` from a nested subdirectory produces identical results to repo root.
        sub_dir = self.repo / "src/nested"
        sub_dir.mkdir(parents=True, exist_ok=True)
        rep_sub = json.loads(run_cmd([str(JSTACK), "stats", "--weeks", "3", "--json"], cwd=sub_dir, env=env).stdout)
        self.assertEqual(rep_sub["rows"], rep["rows"])
        self.assertEqual(rep_sub["reworked_commits"], rep["reworked_commits"])
