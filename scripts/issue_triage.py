#!/usr/bin/env python3
"""Triage a GitHub Issue created from the public forms.

This script checks form completeness, obvious privacy patterns and possible
duplicates. It never changes records, never decides public consensus, and never
marks an issue as accepted.
"""

from __future__ import annotations

import os
import sys
from typing import Any

from common import (
    ISSUE_TYPE_LABELS,
    add_labels,
    api_request,
    default_repo,
    extract_related_entity,
    issue_evidence_gaps,
    issue_kind_from_labels,
    label_names,
    parse_issue_fields,
    privacy_findings,
    remove_label,
    repo_path,
    search_issues,
    upsert_marker_comment,
)

MARKER = "<!-- dsh-go-triage -->"


def analyze_issue(labels: list[str], body: str) -> dict[str, Any]:
    kind = issue_kind_from_labels(labels)
    fields = parse_issue_fields(body)
    gaps = issue_evidence_gaps(kind, fields, labels)
    privacy = privacy_findings(body or "")
    return {
        "kind": kind,
        "fields": fields,
        "gaps": gaps,
        "privacy": privacy,
        "complete": not gaps and not privacy,
        "entity": extract_related_entity(kind, fields),
    }


def build_comment(
    analysis: dict[str, Any],
    duplicates: list[dict[str, Any]] | None,
    duplicate_search_failed: bool = False,
) -> str:
    kind = analysis["kind"]
    kind_label = ISSUE_TYPE_LABELS.get(kind, "未识别（未使用项目模板）")
    lines = [
        MARKER,
        "## 自动形式检查结果",
        "",
        f"- 识别类型：**{kind_label}**",
    ]
    if analysis["complete"]:
        lines.append("- 形式检查：**通过（仅形式检查，不是收录或真实性认定）**")
    else:
        lines.append("- 形式检查：**需要补充或处理**")
    lines.append("")

    if analysis["privacy"]:
        lines.extend(
            [
                "### 隐私风险",
                "",
                "自动扫描发现疑似：**" + "、".join(analysis["privacy"]) + "**。",
                "",
                "请立即编辑本 Issue，删除或遮蔽相关信息。请不要在回复中重复这些内容，也不要在公开区补充更多私人信息。维护者无法仅凭自动扫描确认所有隐私风险，仍需人工检查。",
                "",
            ]
        )

    if analysis["gaps"]:
        lines.extend(["### 需要补充", ""])
        lines.extend(f"- {item}" for item in analysis["gaps"])
        lines.append("")

    if kind is None:
        lines.extend(
            [
                "### 请使用模板",
                "",
                "本仓库关闭了空白 Issue。请关闭此 Issue，并通过仓库的 Issue 模板重新提交；也可以直接编辑本文补全模板字段后等待重新检查。",
                "",
            ]
        )

    if duplicate_search_failed:
        lines.extend(
            [
                "### 重复线索检查",
                "",
                "自动重复检索暂时失败；维护者仍会人工检查重复。",
                "",
            ]
        )
    elif duplicates:
        lines.extend(
            [
                "### 可能相关或重复的既有议题",
                "",
                "以下是自动检索发现的可能相关议题。**相关不等于重复**，请打开核对；如属同一事件，请在原 Issue 补充材料，避免重复提交。",
                "",
            ]
        )
        for item in duplicates[:5]:
            state = item.get("state", "open")
            lines.append(f"- #{item.get('number')} [{item.get('title', '')}]({item.get('html_url', '')})（{state}）")
        lines.append("")

    if analysis["complete"]:
        lines.extend(
            [
                "### 下一步",
                "",
                "字段和独立来源数量达到最低形式要求，等待维护者进行实质核查。**自动检查通过不代表来源真实、事件已核实或公众共识已确认，也不代表会收录。**",
                "",
            ]
        )
    elif not analysis["privacy"]:
        lines.extend(
            [
                "### 下一步",
                "",
                "请编辑本 Issue 补充上述内容。保存后会自动重新触发形式检查；补充完成后不需要另开新 Issue。",
                "",
            ]
        )

    lines.extend(
        [
            "---",
            "自动检查只判断字段、来源数量和明显风险，不验证来源内容，不判断公众共识，也不会把提名移入正式档案。",
        ]
    )
    return "\n".join(lines)


def find_duplicates(issue: dict[str, Any], entity: str) -> tuple[list[dict[str, Any]], bool]:
    if not entity or entity.startswith(("http://", "https://", "#")) or len(entity) < 2:
        return [], False
    repo = default_repo()
    token = os.environ.get("GITHUB_TOKEN", "")
    query = f'repo:{repo} is:issue "{entity[:60]}"'
    try:
        results = search_issues(token, query, per_page=10)
    except Exception as exc:
        print(f"重复线索检索失败：{exc}", file=sys.stderr)
        return [], True
    duplicates = [
        item
        for item in results
        if item.get("number") != issue.get("number") and "pull_request" not in item
    ]
    return duplicates[:5], False


def main() -> int:
    token = os.environ.get("GITHUB_TOKEN", "")
    if not token:
        print("缺少 GITHUB_TOKEN", file=sys.stderr)
        return 2
    number_raw = os.environ.get("ISSUE_NUMBER", "")
    if not number_raw.isdigit():
        print("缺少有效的 ISSUE_NUMBER", file=sys.stderr)
        return 2
    issue_number = int(number_raw)

    issue = api_request("GET", repo_path(f"/issues/{issue_number}"), token)
    labels = label_names(issue)
    analysis = analyze_issue(labels, issue.get("body") or "")

    duplicates: list[dict[str, Any]] = []
    duplicate_search_failed = False
    if analysis["kind"] in {"nomination", "evidence", "response", "status_update"}:
        duplicates, duplicate_search_failed = find_duplicates(issue, analysis["entity"])
    elif analysis["entity"]:
        # For correction forms the "original" field is usually a URL or issue number.
        number_match = None
        import re

        number_match = re.search(r"(?:#|issues/)(\d+)", analysis["entity"])
        if number_match:
            duplicates = [
                {
                    "number": int(number_match.group(1)),
                    "title": "表单指向的既有议题/档案",
                    "state": "参见原议题",
                    "html_url": f"https://github.com/{default_repo()}/issues/{number_match.group(1)}",
                }
            ]

    labels_to_add = ["待人工核查" if analysis["complete"] else "证据不完整"]
    if analysis["kind"]:
        labels_to_add.append(ISSUE_TYPE_LABELS[analysis["kind"]])
    if analysis["privacy"]:
        labels_to_add.append("隐私风险")
    if duplicates:
        labels_to_add.append("可能重复")
    add_labels(token, issue_number, labels_to_add)

    if analysis["complete"]:
        remove_label(token, issue_number, "证据不完整")
    else:
        remove_label(token, issue_number, "待人工核查")
    if not analysis["privacy"]:
        remove_label(token, issue_number, "隐私风险")
    if not duplicate_search_failed:
        if duplicates:
            add_labels(token, issue_number, ["可能重复"])
        else:
            remove_label(token, issue_number, "可能重复")

    comment = build_comment(analysis, duplicates, duplicate_search_failed)
    upsert_marker_comment(token, issue_number, MARKER, comment)

    print(
        f"Issue #{issue_number}: type={analysis['kind'] or 'unknown'}, "
        f"gaps={len(analysis['gaps'])}, privacy={len(analysis['privacy'])}, "
        f"duplicates={len(duplicates)}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
