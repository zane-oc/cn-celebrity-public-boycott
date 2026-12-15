#!/usr/bin/env python3
"""Generate the weekly maintenance report and publish it as an Issue."""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from datetime import date, datetime, timedelta
from typing import Any

from build_index import build as build_indexes
from common import (
    BJT,
    ROOT,
    api_request,
    default_repo,
    get_open_issues,
    iter_cases,
    label_names,
    now_bjt,
    parse_date,
    repo_path,
    search_issues,
    today_bjt,
)

WATCH_LABELS = [
    "待人工核查",
    "证据不完整",
    "可能重复",
    "隐私风险",
    "线索待核查",
    "链接待核查",
    "待复核",
]


def parse_issue_date(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=BJT)
    return parsed.astimezone(BJT)


def recent_changed_files(today: date) -> list[str]:
    since = (today - timedelta(days=7)).isoformat()
    try:
        output = subprocess.check_output(
            [
                "git",
                "-C",
                str(ROOT),
                "log",
                f"--since={since} 00:00:00",
                "--pretty=format:",
                "--name-only",
            ],
            text=True,
            stderr=subprocess.DEVNULL,
        )
    except Exception:
        return []
    files = {line.strip() for line in output.splitlines() if line.strip()}
    return sorted(files)


def case_rows(cases: list[dict[str, Any]], today: date) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    due: list[dict[str, Any]] = []
    stale: list[dict[str, Any]] = []
    for case in cases:
        meta = case["meta"]
        try:
            next_review = parse_date(meta.get("next_review"))
            if next_review <= today:
                due.append(case)
        except Exception:
            pass
        try:
            last_updated = parse_date(meta.get("last_updated"))
            if last_updated < today - timedelta(days=30):
                stale.append(case)
        except Exception:
            pass
    return due, stale


def render_report(
    today: date,
    cases: list[dict[str, Any]],
    issues: list[dict[str, Any]] | None,
    issues_error: str | None,
    monitor_state: dict[str, Any] | None,
) -> str:
    records = [case for case in cases if case["meta"].get("type") == "record"]
    pending = [case for case in cases if case["meta"].get("type") == "pending"]
    due, stale = case_rows(cases, today)
    changed = recent_changed_files(today)
    repo = default_repo()
    lines = [
        f"# 维护周报 {today.isoformat()}",
        "",
        f"> 自动生成于 {now_bjt().isoformat(timespec='seconds')}（Asia/Shanghai）。本报告只做提醒，不自动改变档案状态。",
        "",
        "## 一、概览",
        "",
        "| 项目 | 数量 |",
        "|---|---:|",
        f"| 正式档案（records/） | {len(records)} |",
        f"| 待审核提名（pending/） | {len(pending)} |",
        f"| 已到期复核的档案/提名 | {len(due)} |",
        f"| 超过30天未更新的档案/提名 | {len(stale)} |",
        f"| 开放 Issue | {len(issues) if issues is not None else '未获取'} |",
        "",
        "## 二、档案状态",
        "",
    ]
    if cases:
        lines.extend(["| 文件 | 类型 | 状态 | 最近更新 | 下次复核 |", "|---|---|---|---|---|"])
        for case in sorted(cases, key=lambda c: str(c["meta"].get("id", ""))):
            meta = case["meta"]
            rel = case["path"].relative_to(ROOT).as_posix()
            kind = "正式档案" if meta.get("type") == "record" else "待审核"
            url = f"https://github.com/{repo}/blob/main/{rel}"
            lines.append(
                f"| [{meta.get('title')}]({url}) | {kind} | {meta.get('status')} | "
                f"{meta.get('last_updated')} | {meta.get('next_review')} |"
            )
    else:
        lines.append("当前没有档案或待审核提名。")
    lines.extend(["", "## 三、到期复核与长期未更新", ""])
    if due:
        lines.append("### 已到期")
        for case in due:
            meta = case["meta"]
            rel = case["path"].relative_to(ROOT).as_posix()
            url = f"https://github.com/{repo}/blob/main/{rel}"
            lines.append(f"- [{meta.get('title')}]({url})：应于 {meta.get('next_review')} 前复核")
        lines.append("")
    else:
        lines.extend(["本周没有到期复核项。", ""])
    if stale:
        lines.append("### 超过30天未更新")
        for case in stale:
            meta = case["meta"]
            rel = case["path"].relative_to(ROOT).as_posix()
            url = f"https://github.com/{repo}/blob/main/{rel}"
            lines.append(f"- [{meta.get('title')}]({url})：最近更新 {meta.get('last_updated')}")
        lines.append("")
    else:
        lines.append("没有超过30天未更新的档案/提名。")
        lines.append("")

    lines.extend(["## 四、开放 Issue 与待办", ""])
    if issues_error:
        lines.extend([f"未能获取开放 Issue：{issues_error}", ""])
    elif issues is None:
        lines.extend(["未连接 GitHub API，未获取开放 Issue。", ""])
    else:
        counts = {label: 0 for label in WATCH_LABELS}
        old_issues: list[dict[str, Any]] = []
        for issue in issues:
            names = label_names(issue)
            for label in WATCH_LABELS:
                if label in names:
                    counts[label] += 1
            try:
                if parse_issue_date(issue["created_at"]) < now_bjt() - timedelta(days=14):
                    old_issues.append(issue)
            except Exception:
                pass
        lines.extend(
            [
                "| 标签/事项 | 数量 |",
                "|---|---:|",
            ]
        )
        for label in WATCH_LABELS:
            lines.append(f"| {label} | {counts[label]} |")
        lines.append(f"| 开放超过14天 | {len(old_issues)} |")
        lines.append("")
        if issues:
            lines.append("### 开放 Issue 列表")
            for issue in issues[:30]:
                labels = "、".join(label_names(issue)) or "无标签"
                lines.append(
                    f"- #{issue['number']} [{issue['title']}]({issue.get('html_url', '')}) — {labels}"
                )
            if len(issues) > 30:
                lines.append(f"- 其余 {len(issues) - 30} 个未列出，请查看 Issues 列表。")
            lines.append("")
        else:
            lines.extend(["当前没有开放 Issue。", ""])
        if old_issues:
            lines.append("### 超过14天仍未关闭")
            for issue in old_issues[:20]:
                lines.append(f"- #{issue['number']} [{issue['title']}]({issue.get('html_url', '')})")
            lines.append("")

    lines.extend(["## 五、近7天变更文件", ""])
    if changed:
        for rel in changed[:80]:
            lines.append(f"- `{rel}`")
        if len(changed) > 80:
            lines.append(f"- 其余 {len(changed) - 80} 个文件未列出。")
    else:
        lines.append("最近7天没有记录到文件变更（可能是首次生成或 Git 历史不可用）。")
    lines.extend(["", "## 六、监控状态", ""])
    if monitor_state and monitor_state.get("updated_at"):
        lines.append(f"- 最近一次有新增线索的扫描：{monitor_state.get('updated_at')}")
        lines.append(f"- 去重哈希数量：{len(monitor_state.get('seen', {}))}")
    else:
        lines.append("- 尚无监控状态文件，或尚未发现需要发布的线索。")
    lines.append("- 自动监控只覆盖 `config/monitor.yml` 中的公开 RSS 源；社交平台 API 尚未配置。")
    lines.extend(
        [
            "",
            "## 七、建议动作",
            "",
            "- [ ] 处理“隐私风险”“证据不完整”“可能重复”“待人工核查”Issue；",
            "- [ ] 逐条核查新的 `线索待核查` Issue，不自动收录；",
            "- [ ] 复核到期档案和超过30天未更新档案；",
            "- [ ] 检查新增、更新、撤回和待审核事项是否记录完整；",
            "- [ ] 检查失败的 Actions、依赖更新和失效来源链接；",
            "- [ ] 如需状态变更，人工检查证据后修改文件并重新运行校验。",
            "",
            "---",
            "本报告由脚本自动生成，不是审核结论。项目规则、审核标准和纠错流程见仓库 `docs/`。",
            "",
        ]
    )
    return "\n".join(lines)


def publish_report_issue(token: str, today: date, report: str) -> None:
    repo = default_repo()
    title = f"[维护周报] {today.isoformat()}"
    file_url = f"https://github.com/{repo}/blob/main/reports/weekly/{today.isoformat()}.md"
    body = (
        f"每周自动维护报告，完整文件：[{title}]({file_url})\n\n"
        "> 本 Issue 由自动化创建/更新，不是对任何争议的认定；处理情况请以仓库文件和后续报告为准。\n\n"
        + report
    )
    try:
        existing = search_issues(
            token,
            f'repo:{repo} is:issue in:title "{title}"',
            per_page=5,
        )
    except Exception as exc:
        print(f"查找既有周报 Issue 失败：{exc}", file=sys.stderr)
        existing = []
    matching = next((item for item in existing if item.get("title") == title), None)
    if matching:
        api_request(
            "PATCH",
            repo_path(f"/issues/{matching['number']}"),
            token,
            payload={"body": body},
        )
        print(f"已更新周报 Issue #{matching['number']}")
    else:
        created = api_request(
            "POST",
            repo_path("/issues"),
            token,
            payload={"title": title, "body": body, "labels": ["维护周报"]},
        )
        print(f"已创建周报 Issue #{created['number']}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date", help="覆盖报告日期（YYYY-MM-DD），用于测试")
    parser.add_argument("--no-publish", action="store_true", help="只生成文件，不调用 GitHub API")
    args = parser.parse_args()
    today = date.fromisoformat(args.date) if args.date else today_bjt()
    token = os.environ.get("GITHUB_TOKEN", "")
    repo = default_repo()

    build_indexes()
    cases = [case for case in iter_cases() if not case.get("error")]

    issues: list[dict[str, Any]] | None = None
    issues_error: str | None = None
    if token:
        try:
            issues = get_open_issues(token)
        except Exception as exc:
            issues_error = str(exc)
            print(f"获取开放 Issue 失败：{exc}", file=sys.stderr)

    monitor_state: dict[str, Any] | None = None
    state_path = ROOT / "data" / "monitor-state.json"
    if state_path.exists():
        try:
            import json

            monitor_state = json.loads(state_path.read_text(encoding="utf-8"))
        except Exception:
            monitor_state = None

    report = render_report(today, cases, issues, issues_error, monitor_state)
    weekly_dir = ROOT / "reports" / "weekly"
    weekly_dir.mkdir(parents=True, exist_ok=True)
    report_path = weekly_dir / f"{today.isoformat()}.md"
    report_path.write_text(report, encoding="utf-8")
    (ROOT / "reports" / "latest.md").write_text(report, encoding="utf-8")
    print(f"已生成 {report_path.relative_to(ROOT)} 和 reports/latest.md")

    exit_code = 0
    if args.no_publish:
        print("--no-publish：未创建/更新 GitHub Issue。")
    elif token:
        try:
            publish_report_issue(token, today, report)
        except Exception as exc:
            print(f"发布周报 Issue 失败：{exc}", file=sys.stderr)
            exit_code = 1
    else:
        print("未设置 GITHUB_TOKEN：已生成本地报告，未创建 GitHub Issue。")
    if issues_error:
        print(f"注意：开放 Issue 数据未完整获取：{issues_error}", file=sys.stderr)
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
