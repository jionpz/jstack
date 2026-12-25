"""Tests for JStack v6.0.1 `./jstack stats` rework blame, weekly PR search, GraphQL needs-human, partial failure, multi-host gh, origin/HEAD, and offline fallback."""
from __future__ import annotations

import datetime as dt
import json
import os
import subprocess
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

    def _prepare_no_gh_env(self) -> dict[str, str]:
        for tool in ("bash", "git", "python3", "dirname", "pwd", "mktemp", "rm"):
            real = run_cmd(["which", tool]).stdout.strip()
            if real and not (self.iso.bin_dir / tool).exists():
                (self.iso.bin_dir / tool).symlink_to(real)
        return self.iso.env(inherit_path=False)

    def test_rework_detection_exclusions_pr_split_needs_human_and_offline_fallback(self) -> None:
        now = int(time.time())
        self._commit_at(now - 25 * 86400, "chore: initial scaffold", {"src/calc.py": "def base():\n    return 1\n"})
        t0 = now - 20 * 86400

        sha_a = self._commit_at(t0 + 2 * 86400, "feat: add discount (#1)", {
            "src/calc.py": "def base():\n    return 1\n\ndef discount(x):\n    return x - 999\n",
        })
        sha_b = self._commit_at(t0 + 2 * 86400 + 3600, "feat: add tax (#2)", {
            "src/tax.py": "def tax(x):\n    return x * 2\n",
            "docs/guide.md": "old doc line\n",
            "tests/test_tax.py": "assert 1 == 1\n",
            "package-lock.json": '{"lock": 1}\n',
            "migrations/001.sql": "SELECT 1;\n",
        })
        sha_c = self._commit_at(t0 + 2 * 86400 + 7200, "feat: quick hack (#3)", {
            "src/ctrl.py": "def ctrl():\n    return 1 / 0\n",
        })
        sha_fix = self._commit_at(t0 + 4 * 86400, "fix: repair discount and ctrl (#4)", {
            "src/calc.py": "def base():\n    return 1\n\ndef discount(x):\n    return max(0, x - 10)\n",
            "src/ctrl.py": "def ctrl():\n    return 42\n",
            "docs/guide.md": "updated doc line\n",
            "tests/test_tax.py": "assert 2 == 2\n",
            "package-lock.json": '{"lock": 2}\n',
            "migrations/001.sql": "SELECT 2;\n",
        })
        self._commit_at(now - 2 * 86400, "feat: brand new feature (#5)", {
            "src/new.py": "NEW = True\n",
        })

        no_gh_env = self._prepare_no_gh_env()

        # 1a. Missing `gh` binary: 2 metric columns + 1-line reason, exit 0.
        r_off = run_cmd([str(JSTACK), "stats", "--weeks", "3"], cwd=self.repo, env=no_gh_env)
        self.assertEqual(r_off.returncode, 0, r_off.stderr)
        self.assertIn("| 周（UTC） | 合入数 | 返工率 |", r_off.stdout)
        self.assertNotIn("一次过", r_off.stdout)
        self.assertIn("50% (2/4)", r_off.stdout)
        self.assertIn("未满 7 天", r_off.stdout)
        self.assertIn("未安装 gh CLI", r_off.stdout)
        self.assertNotIn("AliceSensitiveName", r_off.stdout)

        # 1b. `gh repo view` failing (e.g. unauthenticated for this repo): 2 metric columns + 1-line reason, exit 0.
        self.iso.write_shim("gh", "#!/bin/sh\necho 'not logged into github.com as AliceSensitiveName' >&2\nexit 1\n")
        r_unauth = run_cmd([str(JSTACK), "stats", "--weeks", "3"], cwd=self.repo, env=no_gh_env)
        self.assertEqual(r_unauth.returncode, 0, r_unauth.stderr)
        self.assertIn("| 周（UTC） | 合入数 | 返工率 |", r_unauth.stdout)
        self.assertNotIn("一次过", r_unauth.stdout)
        self.assertIn("注：未显示 GitHub PR / Issue 统计列", r_unauth.stdout)
        self.assertNotIn("AliceSensitiveName", r_unauth.stdout)

        r_off_json = json.loads(run_cmd([str(JSTACK), "stats", "--weeks", "3", "--json"], cwd=self.repo, env=no_gh_env).stdout)
        rw_shas = {item["commit"] for item in r_off_json["reworked_commits"]}
        self.assertEqual(rw_shas, {sha_a, sha_c})
        self.assertNotIn(sha_b, rw_shas)
        self.assertNotIn(sha_fix, rw_shas)

        # 2. Multi-host `gh`: `gh auth status` FAILS (exit 1 because a secondary GHE host expired),
        #    while `gh repo view` SUCCEEDS -> all 6 columns still render normally!
        prs_payload = [
            {"number": 1, "mergedAt": _iso_utc(t0 + 2 * 86400), "mergeCommit": {"oid": sha_a}, "body": f"验证版本：{sha_a}\n复核：1 轮，PASS，subagent\n"},
            {"number": 2, "mergedAt": _iso_utc(t0 + 2 * 86400 + 3600), "mergeCommit": {"oid": sha_b}, "body": f"验证版本：{sha_b}\n复核：2 轮，PASS+NOTES，subagent\n"},
            {"number": 3, "mergedAt": _iso_utc(t0 + 2 * 86400 + 7200), "mergeCommit": {"oid": sha_c}, "body": "no review metadata\n"},
            {"number": 4, "mergedAt": _iso_utc(t0 + 4 * 86400), "mergeCommit": {"oid": sha_fix}, "body": "no review metadata\n"},
        ]
        nh_t1 = t0 + 3 * 86400
        gql_payload = {
            "data": {
                "repository": {
                    "issues": {
                        "pageInfo": {"hasNextPage": False, "endCursor": None},
                        "nodes": [
                            {
                                "number": 10,
                                "timelineItems": {
                                    "pageInfo": {"hasNextPage": False, "endCursor": None},
                                    "nodes": [
                                        {"__typename": "LabeledEvent", "createdAt": _iso_utc(nh_t1), "label": {"name": "needs-human"}},
                                        {"__typename": "UnlabeledEvent", "createdAt": _iso_utc(nh_t1 + 4 * 3600), "label": {"name": "needs-human"}},
                                    ],
                                },
                            },
                            {
                                "number": 11,
                                "timelineItems": {
                                    "pageInfo": {"hasNextPage": False, "endCursor": None},
                                    "nodes": [
                                        {"__typename": "LabeledEvent", "createdAt": _iso_utc(nh_t1 + 3600), "label": {"name": "needs-human"}},
                                        {"__typename": "ClosedEvent", "createdAt": _iso_utc(nh_t1 + 9 * 3600)},
                                    ],
                                },
                            },
                        ],
                    }
                }
            }
        }
        self.iso.write_shim("gh", f"""#!{sys.executable}
import json, sys
args = sys.argv[1:]
if args[:2] == ["auth", "status"]:
    print("ghe.corp.internal: token expired", file=sys.stderr)
    sys.exit(1)
if args[:2] == ["repo", "view"]:
    print(json.dumps({{"nameWithOwner": "acme/biz", "url": "https://github.com/acme/biz"}}))
    sys.exit(0)
if args[:2] == ["pr", "list"]:
    print(json.dumps({prs_payload!r}))
    sys.exit(0)
if args[:2] == ["api", "graphql"]:
    print(json.dumps({gql_payload!r}))
    sys.exit(0)
sys.exit(1)
""")

        r_on = run_cmd([str(JSTACK), "stats", "--weeks", "3"], cwd=self.repo, env=no_gh_env)
        self.assertEqual(r_on.returncode, 0, r_on.stderr)
        self.assertIn("有复核 50% (1/2) / 无复核 50% (1/2)", r_on.stdout)
        self.assertIn("| 50% (1/2) | 1.5 | 2 次（中位 6.0h） |", r_on.stdout)
        self.assertNotIn("AliceSensitiveName", r_on.stdout)

    def test_non_ascii_paths_sql_hunk_dashes_license_code_backtick_review_and_graphql_timeline_paging(self) -> None:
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

        (self.iso.home / ".gitconfig").write_text("[color]\n\tui = always\n\tdiff = always\n", encoding="utf-8")
        env = self._prepare_no_gh_env()

        prs = [
            {"number": 11, "mergedAt": _iso_utc(t0), "mergeCommit": {"oid": sha_cn}, "body": f"```foo``` 报错已修\n\n- `验证版本：{sha_cn}`\n- `复核：1 轮，PASS+NOTES，subagent`\n"},
            {"number": 12, "mergedAt": _iso_utc(t0 + 1800), "mergeCommit": {"oid": sha_fail_pr}, "body": f"验证版本：{sha_fail_pr}\n- **复核**：1 轮，FAIL（未达 PASS），subagent\n"},
            {"number": 14, "mergedAt": _iso_utc(t0 + 2400), "mergeCommit": {"oid": sha_fenced_pr}, "body": "> Example:\n> ```markdown\n> 复核：1 轮，PASS，subagent\n> ```\n- List example:\n    ```markdown\n    复核：1 轮，PASS，subagent\n    ```\nNo actual review ran.\n"},
        ]
        # Test both issue-level pagination (page 1 -> page 2) AND single-issue timelineItems pagination (tcur1 -> done).
        gql_issues_p1 = {
            "data": {"repository": {"issues": {
                "pageInfo": {"hasNextPage": True, "endCursor": "icursor_2"},
                "nodes": [{"number": 99, "timelineItems": {"pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": []}}],
            }}}
        }
        gql_issues_p2 = {
            "data": {"repository": {"issues": {
                "pageInfo": {"hasNextPage": False, "endCursor": None},
                "nodes": [{
                    "number": 21,
                    "timelineItems": {
                        "pageInfo": {"hasNextPage": True, "endCursor": "tcur_2"},
                        "nodes": [{"__typename": "LabeledEvent", "createdAt": _iso_utc(t0 + 3600), "label": {"name": "needs-human"}}],
                    },
                }],
            }}}
        }
        gql_single_tl_p2 = {
            "data": {"repository": {"issue": {"timelineItems": {
                "pageInfo": {"hasNextPage": False, "endCursor": None},
                "nodes": [{"__typename": "UnlabeledEvent", "createdAt": _iso_utc(t0 + 7200), "label": {"name": "needs-human"}}],
            }}}}
        }
        self.iso.write_shim("gh", f"""#!{sys.executable}
import json, sys
a = sys.argv[1:]
if a[:2] == ["repo", "view"]: print('{{"nameWithOwner":"acme/biz"}}'); sys.exit(0)
if a[:2] == ["pr", "list"]: print(json.dumps({prs!r})); sys.exit(0)
if a[:2] == ["api", "graphql"]:
    joined = " ".join(a)
    if "number=21" in joined:
        print(json.dumps({gql_single_tl_p2!r}))
    elif "cursor=icursor_2" in joined:
        print(json.dumps({gql_issues_p2!r}))
    else:
        print(json.dumps({gql_issues_p1!r}))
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

        sub_dir = self.repo / "src/nested"
        sub_dir.mkdir(parents=True, exist_ok=True)
        rep_sub = json.loads(run_cmd([str(JSTACK), "stats", "--weeks", "3", "--json"], cwd=sub_dir, env=env).stdout)
        self.assertEqual(rep_sub["rows"], rep["rows"])
        self.assertEqual(rep_sub["reworked_commits"], rep["reworked_commits"])

    def test_high_volume_2160_commits_weekly_pr_search_graphql_partial_failure_and_origin_head(self) -> None:
        hv_repo = self.iso.base / "hv-repo"
        hv_repo.mkdir(parents=True)
        run_cmd(["git", "init", "-qb", "main"], cwd=hv_repo)
        run_cmd(["git", "remote", "add", "origin", "https://github.com/acme/hv.git"], cwd=hv_repo)

        now = int(time.time())
        w_start = now - 8 * 7 * 86400
        # Fast-import 2,160 commits on `refs/heads/main` (270 per week * 8 weeks) PLUS 25 extra commits on `refs/remotes/origin/main` (total 2,185 > 2,000!).
        stream_lines: list[str] = []
        pr_records: list[dict[str, Any]] = []
        commit_num = 0
        for w_idx in range(8):
            b0 = w_start + w_idx * 7 * 86400
            count_in_week = 270
            for j in range(count_in_week):
                commit_num += 1
                ts = b0 + 3600 + j * 180
                blob = f"VAL = {commit_num}\n"
                stream_lines.append("blob")
                stream_lines.append(f"mark :{commit_num}")
                stream_lines.append(f"data {len(blob)}")
                stream_lines.append(blob)
                stream_lines.append("commit refs/heads/main")
                stream_lines.append(f"mark :{10000 + commit_num}")
                stream_lines.append(f"author Dev <dev@example.com> {ts} +0000")
                stream_lines.append(f"committer Dev <dev@example.com> {ts} +0000")
                msg = f"feat: change {commit_num} (#{commit_num})\n"
                stream_lines.append(f"data {len(msg)}")
                stream_lines.append(msg)
                if commit_num > 1:
                    stream_lines.append(f"from :{10000 + commit_num - 1}")
                stream_lines.append(f"M 100644 :{commit_num} src/app.py")
                pr_records.append({
                    "number": commit_num,
                    "ts": ts,
                    "mergedAt": _iso_utc(ts),
                    "mergeCommit": {"oid": ""},
                    "body": f"验证版本：{'a' * 40}\n复核：1 轮，PASS，subagent\n",
                })

        # Add 25 more commits ONLY on `refs/remotes/origin/main` (local `main` lags behind by 25 commits!).
        b_last = w_start + 7 * 7 * 86400
        for j in range(25):
            commit_num += 1
            ts = b_last + 50000 + j * 60
            blob = f"REMOTE_VAL = {commit_num}\n"
            stream_lines.append("blob")
            stream_lines.append(f"mark :{commit_num}")
            stream_lines.append(f"data {len(blob)}")
            stream_lines.append(blob)
            stream_lines.append("commit refs/remotes/origin/main")
            stream_lines.append(f"mark :{10000 + commit_num}")
            stream_lines.append(f"author Dev <dev@example.com> {ts} +0000")
            stream_lines.append(f"committer Dev <dev@example.com> {ts} +0000")
            msg = f"feat: remote ahead {commit_num} (#{commit_num})\n"
            stream_lines.append(f"data {len(msg)}")
            stream_lines.append(msg)
            stream_lines.append(f"from :{10000 + commit_num - 1}")
            stream_lines.append(f"M 100644 :{commit_num} src/app.py")
            pr_records.append({
                "number": commit_num,
                "ts": ts,
                "mergedAt": _iso_utc(ts),
                "mergeCommit": {"oid": ""},
                "body": f"验证版本：{'b' * 40}\n复核：1 轮，PASS，subagent\n",
            })

        fi = subprocess.run(["git", "-C", str(hv_repo), "fast-import", "--quiet"], input="\n".join(stream_lines) + "\n", text=True, capture_output=True, check=False)
        self.assertEqual(fi.returncode, 0, fi.stderr)
        run_cmd(["git", "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main"], cwd=hv_repo)

        # Build 56 needs-human events across Weeks 1..7 (8 per week * 7 = 56) split across 15 GraphQL pages.
        gql_pages: list[dict[str, Any]] = []
        issue_nodes: list[dict[str, Any]] = []
        for w_idx in range(7):
            b0 = w_start + w_idx * 7 * 86400
            for k in range(8):
                inum = w_idx * 10 + k + 1
                t_lbl = b0 + 7200 + k * 600
                issue_nodes.append({
                    "number": inum,
                    "timelineItems": {
                        "pageInfo": {"hasNextPage": False, "endCursor": None},
                        "nodes": [
                            {"__typename": "LabeledEvent", "createdAt": _iso_utc(t_lbl), "label": {"name": "needs-human"}},
                            {"__typename": "UnlabeledEvent", "createdAt": _iso_utc(t_lbl + 7200), "label": {"name": "needs-human"}},
                        ],
                    },
                })
        # Split 56 issues across 15 pages (~4 issues per page) to exercise 15-request pagination.
        chunk_sz = 4
        chunks = [issue_nodes[i:i + chunk_sz] for i in range(0, len(issue_nodes), chunk_sz)]
        for idx_c, ch in enumerate(chunks):
            has_next = idx_c < len(chunks) - 1
            gql_pages.append({
                "data": {"repository": {"issues": {
                    "pageInfo": {"hasNextPage": has_next, "endCursor": f"pcur_{idx_c + 1}" if has_next else None},
                    "nodes": ch,
                }}}
            })

        prs_file = self.iso.base / "hv_prs.json"
        gql_file = self.iso.base / "hv_gql.json"
        prs_file.write_text(json.dumps(pr_records), encoding="utf-8")
        gql_file.write_text(json.dumps(gql_pages), encoding="utf-8")

        # Shim enforces `--search merged:<start>..<end>` filtering (would fail if stats only fetched top 500 without search!),
        # and supports `FAIL_PR_CALL_INDEX` / `FAIL_GQL_PAGE_INDEX` failure injection.
        self.iso.write_shim("gh", f"""#!{sys.executable}
import datetime as dt, json, os, re, sys
from pathlib import Path

state_f = Path({str(self.iso.base / "pr_call_counter.txt")!r})
prs = json.loads(Path({str(prs_file)!r}).read_text())
pages = json.loads(Path({str(gql_file)!r}).read_text())
a = sys.argv[1:]

if a[:2] == ["auth", "status"]:
    sys.exit(1)
if a[:2] == ["repo", "view"]:
    print('{{"nameWithOwner":"acme/hv"}}')
    sys.exit(0)
if a[:2] == ["pr", "list"]:
    idx = int(state_f.read_text()) if state_f.is_file() else 0
    state_f.write_text(str(idx + 1))
    if os.environ.get("FAIL_PR_CALL_INDEX") == str(idx):
        print("HTTP 502 Bad Gateway", file=sys.stderr)
        sys.exit(1)
    if "--search" not in a:
        print(json.dumps(prs[-500:]))
        sys.exit(0)
    sq = a[a.index("--search") + 1]
    m = re.match(r"^merged:(.+?)\\.\\.(.+)$", sq)
    if not m:
        sys.exit(2)
    def parse_z(s):
        return int(dt.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp())
    t1, t2 = parse_z(m.group(1)), parse_z(m.group(2))
    matched = [ {{k: v for k, v in p.items() if k != "ts"}} for p in prs if t1 <= p["ts"] <= t2 ]
    print(json.dumps(matched[:1000]))
    sys.exit(0)
if a[:2] == ["api", "graphql"]:
    joined = " ".join(a)
    m = re.search(r"cursor=pcur_(\\d+)", joined)
    p_idx = int(m.group(1)) if m else 0
    if os.environ.get("FAIL_GQL_PAGE_INDEX") == str(p_idx):
        print('{{"errors":[{{"message":"upstream timeout"}}]}}')
        sys.exit(0)
    print(json.dumps(pages[p_idx]))
    sys.exit(0)
sys.exit(1)
""")

        env = self._prepare_no_gh_env()

        # Run 1: Full 2,185-commit 8-week run -> every week finds 100% of PR bodies, 56 needs-human (8/week in Weeks 1..7), and uses origin/main (Week 8 merged = 295, not 270!).
        rep_full = json.loads(run_cmd([str(JSTACK), "stats", "--weeks", "8", "--json"], cwd=hv_repo, env=env).stdout)
        self.assertEqual(rep_full["default_ref"], "origin/main")
        self.assertEqual(sum(r["merged"] for r in rep_full["rows"]), 2185)
        self.assertEqual(rep_full["rows"][-1]["merged"], 295)
        for w_i in range(7):
            row = rep_full["rows"][w_i]
            self.assertEqual(row["rework"], "有复核 0% (0/270) / 无复核 —", f"week {w_i} missed PR bodies: {row}")
            self.assertEqual(row["first_pass"], "100% (270/270)")
            self.assertEqual(row["needs_human"], "8 次（中位 2.0h）")
        self.assertEqual(rep_full["rows"][7]["first_pass"], "100% (295/295)")
        self.assertEqual(rep_full["rows"][7]["needs_human"], "0")

        # Run 2: Fail ONLY Week 3's PR query (`FAIL_PR_CALL_INDEX=2`) -> Week 3 writes `数据不全`, other 7 weeks unaffected!
        counter_f = self.iso.base / "pr_call_counter.txt"
        if counter_f.exists():
            counter_f.unlink()
        rep_part = json.loads(run_cmd([str(JSTACK), "stats", "--weeks", "8", "--json"], cwd=hv_repo, env={**env, "FAIL_PR_CALL_INDEX": "2"}).stdout)
        for w_i, row in enumerate(rep_part["rows"]):
            if w_i == 2:
                self.assertEqual(row["rework"], "数据不全")
                self.assertEqual(row["first_pass"], "数据不全")
                self.assertEqual(row["avg_rounds"], "数据不全")
                self.assertEqual(row["needs_human"], "8 次（中位 2.0h）")
            elif w_i < 7:
                self.assertEqual(row["first_pass"], "100% (270/270)")
                self.assertEqual(row["needs_human"], "8 次（中位 2.0h）")
            else:
                self.assertEqual(row["first_pass"], "100% (295/295)")

        # Run 3: Fail page 3 of GraphQL (`FAIL_GQL_PAGE_INDEX=3`) -> `问人` writes `数据不全` (never `0`), PR columns unaffected!
        if counter_f.exists():
            counter_f.unlink()
        rep_gql_fail = json.loads(run_cmd([str(JSTACK), "stats", "--weeks", "8", "--json"], cwd=hv_repo, env={**env, "FAIL_GQL_PAGE_INDEX": "3"}).stdout)
        for w_i, row in enumerate(rep_gql_fail["rows"]):
            self.assertEqual(row["needs_human"], "数据不全")
            if w_i < 7:
                self.assertEqual(row["first_pass"], "100% (270/270)")

    def test_generated_ts_excluded_shallow_clone_and_git_command_failures_marked_incomplete(self) -> None:
        now = int(time.time())
        no_gh_env = self._prepare_no_gh_env()

        # 1. Two-commit repo where day-2 `fix:` only touches `client.generated.ts` -> 0% rework (excluded per #244 Section 7!).
        gen_repo = self.iso.base / "gen-repo"
        gen_repo.mkdir(parents=True)
        run_cmd(["git", "init", "-qb", "main"], cwd=gen_repo)
        run_cmd(["git", "config", "user.name", "Dev"], cwd=gen_repo)
        run_cmd(["git", "config", "user.email", "dev@example.com"], cwd=gen_repo)
        t_base = now - 12 * 86400
        for ts, msg, content in (
            (t_base, "feat: add api client", "export const v = 1;\n"),
            (t_base + 86400, "fix: update generated client", "export const v = 2;\n"),
        ):
            (gen_repo / "client.generated.ts").write_text(content, encoding="utf-8")
            run_cmd(["git", "add", "-A"], cwd=gen_repo)
            d_s = f"{ts} +0000"
            run_cmd(["git", "commit", "-qm", msg], cwd=gen_repo, env={**no_gh_env, "GIT_AUTHOR_DATE": d_s, "GIT_COMMITTER_DATE": d_s})

        rep_gen = json.loads(run_cmd([str(JSTACK), "stats", "--weeks", "2", "--json"], cwd=gen_repo, env=no_gh_env).stdout)
        self.assertTrue(rep_gen["git_complete"])
        self.assertEqual(rep_gen["rows"][0]["merged"], 2)
        self.assertEqual(rep_gen["rows"][0]["rework"], "0% (0/2)")
        self.assertEqual(rep_gen["reworked_commits"], [])

        # 2. Full repo (8 commits in Week 1, 16 commits in Week 2; 2/8 = 25% reworked in Week 1) vs `--depth 1` shallow clone!
        full_repo = self.iso.base / "full-repo"
        full_repo.mkdir(parents=True)
        run_cmd(["git", "init", "-qb", "main"], cwd=full_repo)
        run_cmd(["git", "config", "user.name", "Dev"], cwd=full_repo)
        run_cmd(["git", "config", "user.email", "dev@example.com"], cwd=full_repo)

        w1_base = now - 12 * 86400
        for i in range(6):
            (full_repo / f"m{i}.py").write_text(f"v = {i}\n", encoding="utf-8")
            run_cmd(["git", "add", "-A"], cwd=full_repo)
            ds = f"{w1_base + i * 600} +0000"
            run_cmd(["git", "commit", "-qm", f"feat: m{i}"], cwd=full_repo, env={**no_gh_env, "GIT_AUTHOR_DATE": ds, "GIT_COMMITTER_DATE": ds})
        # 2 fixes reworking m0.py and m1.py -> total 8 commits in Week 1, 2 reworked (25% = 2/8).
        for i in range(2):
            (full_repo / f"m{i}.py").write_text(f"v = {i + 100}\n", encoding="utf-8")
            run_cmd(["git", "add", "-A"], cwd=full_repo)
            ds = f"{w1_base + 7200 + i * 600} +0000"
            run_cmd(["git", "commit", "-qm", f"fix: m{i}"], cwd=full_repo, env={**no_gh_env, "GIT_AUTHOR_DATE": ds, "GIT_COMMITTER_DATE": ds})

        w2_base = now - 3 * 86400
        for j in range(16):
            (full_repo / "curr.py").write_text(f"c = {j}\n", encoding="utf-8")
            run_cmd(["git", "add", "-A"], cwd=full_repo)
            ds = f"{w2_base + j * 600} +0000"
            run_cmd(["git", "commit", "-qm", f"feat: curr {j}"], cwd=full_repo, env={**no_gh_env, "GIT_AUTHOR_DATE": ds, "GIT_COMMITTER_DATE": ds})

        rep_full = json.loads(run_cmd([str(JSTACK), "stats", "--weeks", "2", "--json"], cwd=full_repo, env=no_gh_env).stdout)
        self.assertTrue(rep_full["git_complete"])
        self.assertEqual([r["merged"] for r in rep_full["rows"]], [8, 16])
        self.assertEqual(rep_full["rows"][0]["rework"], "25% (2/8)")

        # Depth-1 shallow clone of the exact same HEAD must NOT output `[0, 1]`; both weeks are marked incomplete (`None` / `数据不全`)!
        shallow_repo = self.iso.base / "shallow-repo"
        run_cmd(["git", "clone", "-q", "--depth", "1", f"file://{full_repo}", str(shallow_repo)], env=no_gh_env)
        r_sh_txt = run_cmd([str(JSTACK), "stats", "--weeks", "2"], cwd=shallow_repo, env=no_gh_env)
        self.assertEqual(r_sh_txt.returncode, 0, r_sh_txt.stderr)
        self.assertIn("数据不全", r_sh_txt.stdout)
        self.assertIn("浅克隆", r_sh_txt.stdout)
        rep_sh = json.loads(run_cmd([str(JSTACK), "stats", "--weeks", "2", "--json"], cwd=shallow_repo, env=no_gh_env).stdout)
        self.assertTrue(rep_sh["is_shallow"])
        self.assertFalse(rep_sh["git_complete"])
        self.assertEqual([r["merged"] for r in rep_sh["rows"]], [None, None])
        self.assertEqual([r["rework"] for r in rep_sh["rows"]], ["数据不全", "数据不全"])

        # 3. Inject `git blame` failure on `full_repo` -> Week 1 rework becomes `数据不全` (never `0% (0/8)`)!
        real_git = os.readlink(self.iso.bin_dir / "git")
        (self.iso.bin_dir / "git").unlink()
        self.iso.write_shim("git", f"""#!{sys.executable}
import os, subprocess, sys
subcmd = os.environ.get("FAIL_GIT_SUBCMD", "")
if subcmd and subcmd in sys.argv[1:]:
    print(f"injected git {{subcmd}} error", file=sys.stderr)
    sys.exit(128)
raise SystemExit(subprocess.call([{real_git!r}, *sys.argv[1:]]))
""")
        rep_blame_err = json.loads(run_cmd([str(JSTACK), "stats", "--weeks", "2", "--json"], cwd=full_repo, env={**no_gh_env, "FAIL_GIT_SUBCMD": "blame"}).stdout)
        self.assertFalse(rep_blame_err["git_complete"])
        self.assertFalse(rep_blame_err["rows"][0]["rework_complete"])
        self.assertEqual(rep_blame_err["rows"][0]["merged"], 8)
        self.assertEqual(rep_blame_err["rows"][0]["rework"], "数据不全")
        txt_blame_err = run_cmd([str(JSTACK), "stats", "--weeks", "2"], cwd=full_repo, env={**no_gh_env, "FAIL_GIT_SUBCMD": "blame"}).stdout
        self.assertIn("git blame 执行失败", txt_blame_err)

        # 4. Inject `git log` failure -> `git_complete=False`, all merged & rework cells become `数据不全`!
        rep_log_err = json.loads(run_cmd([str(JSTACK), "stats", "--weeks", "2", "--json"], cwd=full_repo, env={**no_gh_env, "FAIL_GIT_SUBCMD": "log"}).stdout)
        self.assertFalse(rep_log_err["git_complete"])
        self.assertEqual([r["merged"] for r in rep_log_err["rows"]], [None, None])
        self.assertEqual([r["rework"] for r in rep_log_err["rows"]], ["数据不全", "数据不全"])

        # 5. Brand-new empty `git init` repository (unborn HEAD) reports clean 0 merged commits (`git_complete=True`), not `git log 执行失败`.
        empty_repo = self.iso.base / "empty-unborn"
        empty_repo.mkdir(parents=True)
        run_cmd(["git", "init", "-qb", "main"], cwd=empty_repo, env=no_gh_env)
        rep_empty = json.loads(run_cmd([str(JSTACK), "stats", "--weeks", "2", "--json"], cwd=empty_repo, env=no_gh_env).stdout)
        self.assertTrue(rep_empty["git_complete"])
        self.assertEqual([r["merged"] for r in rep_empty["rows"]], [0, 0])
        self.assertEqual([r["rework"] for r in rep_empty["rows"]], ["—", "—"])
