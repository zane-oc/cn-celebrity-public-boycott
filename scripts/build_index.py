#!/usr/bin/env python3
"""Generate INDEX.md and evidence/index.md from case front matter."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

from common import (
    ROOT,
    SOURCE_KIND_LABELS,
    iter_cases,
    parse_date,
    today_bjt,
)


def md_escape(value: Any) -> str:
    return str(value or "").replace("|", "\\|").replace("\n", " ").strip()


def case_updated_date(cases: list[dict[str, Any]]) -> str:
    dates = []
    for case in cases:
        try:
            dates.append(parse_date(case["meta"].get("last_updated")))
        except Exception:
            continue
    return (max(dates) if dates else today_bjt()).isoformat()


def sort_cases(cases: list[dict[str, Any]]) -> list[dict[str, Any]]:
    def key(case: dict[str, Any]) -> tuple[str, str]:
        try:
            event = parse_date(case["meta"].get("event_date")).isoformat()
        except Exception:
            event = "0000-00-00"
        return (event, str(case["meta"].get("id", "")))

    return sorted(cases, key=key, reverse=True)


def render_index(cases: list[dict[str, Any]]) -> str:
    records = sort_cases([case for case in cases if case["meta"].get("type") == "record"])
    pending = sort_cases([case for case in cases if case["meta"].get("type") == "pending"])
    lines = [
        "# 档案索引",
        "",
        "> 本文件由 `scripts/build_index.py` 根据 `records/` 和 `pending/` 的 front matter 自动生成，请勿手工修改。",
        f"> 数据截至：{case_updated_date(cases)}。状态和正文以对应文件为准。",
        "",
        "## 数量概览",
        "",
        "| 目录 | 数量 | 说明 |",
        "|---|---:|---|",
        f"| `records/` 正式档案 | {len(records)} | 通过全部收录标准的事件 |",
        f"| `pending/` 待审核提名 | {len(pending)} | 尚未达到正式收录标准 |",
        "",
        "> 正式档案为 0 表示目前没有事件达到收录标准，不表示项目未运行；待审核提名不是正式名单，也不代表当事人已被认定存在抵制共识。",
        "",
        f"## 正式档案（{len(records)}）",
        "",
    ]
    if records:
        lines.extend(
            [
                "| 事件 | 对象 | 状态 | 事件日期 | 最近更新 | 下次复核 |",
                "|---|---|---|---|---|---|",
            ]
        )
        for case in records:
            meta = case["meta"]
            link = f"records/{case['path'].name}"
            subjects = "、".join(str(s) for s in (meta.get("subjects") or []))
            lines.append(
                f"| [{md_escape(meta.get('title'))}]({link}) | {md_escape(subjects)} | "
                f"{md_escape(meta.get('status'))} | {md_escape(meta.get('event_date'))} | "
                f"{md_escape(meta.get('last_updated'))} | {md_escape(meta.get('next_review'))} |"
            )
    else:
        lines.append("目前没有正式档案。最新的待审核提名仍处于证据核查阶段。")

    lines.extend(["", f"## 待审核提名（{len(pending)}）", ""])
    if pending:
        lines.extend(
            [
                "| 事件 | 对象 | 状态 | 事件日期 | 最近更新 | 下次复核 |",
                "|---|---|---|---|---|---|",
            ]
        )
        for case in pending:
            meta = case["meta"]
            link = f"pending/{case['path'].name}"
            subjects = "、".join(str(s) for s in (meta.get("subjects") or []))
            lines.append(
                f"| [{md_escape(meta.get('title'))}]({link}) | {md_escape(subjects)} | "
                f"{md_escape(meta.get('status'))} | {md_escape(meta.get('event_date'))} | "
                f"{md_escape(meta.get('last_updated'))} | {md_escape(meta.get('next_review'))} |"
            )
    else:
        lines.append("目前没有待审核提名。")

    lines.extend(
        [
            "",
            "## 说明",
            "",
            "- 状态定义和转换条件见 [状态与复核流程](docs/status-workflow.md)。",
            "- 收录标准见 [审核标准](docs/review-standard.md)。",
            "- 来源清单见 [证据索引](evidence/index.md)。",
            "- 自动检查通过不等于收录；正式档案由维护者在证据核查后写入。",
            "",
        ]
    )
    return "\n".join(lines)


def render_evidence_index(cases: list[dict[str, Any]]) -> str:
    lines = [
        "# 公开证据索引",
        "",
        "> 本文件由 `scripts/build_index.py` 根据档案 front matter 自动生成，请勿手工修改。",
        f"> 数据截至：{case_updated_date(cases)}。来源权利归原权利人所有；本索引只提供引用、摘要和链接。",
        "",
        "来源类型说明见 [证据规范](../docs/evidence-standard.md)。S 编号在各自档案内有效。",
        "",
    ]
    if not cases:
        lines.extend(["## 当前没有来源", "", "尚无正式档案或待审核提名。", ""])
        return "\n".join(lines)

    for case in sort_cases(cases):
        meta = case["meta"]
        case_type = "正式档案" if meta.get("type") == "record" else "待审核提名"
        case_link = f"../{meta.get('type', 'pending')}s/{case['path'].name}"
        if meta.get("type") == "record":
            case_link = f"../records/{case['path'].name}"
        else:
            case_link = f"../pending/{case['path'].name}"
        lines.extend(
            [
                f"## {md_escape(meta.get('title'))}",
                "",
                f"- 类型：{case_type}",
                f"- 状态：{md_escape(meta.get('status'))}",
                f"- 档案：[{md_escape(meta.get('title'))}]({case_link})",
                f"- 最近更新：{md_escape(meta.get('last_updated'))}",
                "",
                "| ID | 发布者 | 标题 | 日期 | 类型 | 支持内容 | 链接 |",
                "|---|---|---|---|---|---|---|",
            ]
        )
        for source in meta.get("sources") or []:
            supports = "；".join(str(s) for s in (source.get("supports") or []))
            lines.append(
                f"| {md_escape(source.get('id'))} | {md_escape(source.get('publisher'))} | "
                f"{md_escape(source.get('title'))} | {md_escape(source.get('published_at'))} | "
                f"{md_escape(SOURCE_KIND_LABELS.get(source.get('kind'), source.get('kind')))} | "
                f"{md_escape(supports)} | [打开来源]({source.get('url')}) |"
            )
        lines.append("")
    return "\n".join(lines)


def write_if_changed(path: Path, content: str) -> bool:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and path.read_text(encoding="utf-8") == content:
        return False
    path.write_text(content, encoding="utf-8")
    return True


def build() -> list[Path]:
    cases = [case for case in iter_cases() if not case.get("error")]
    changed: list[Path] = []
    index_path = ROOT / "INDEX.md"
    evidence_path = ROOT / "evidence" / "index.md"
    if write_if_changed(index_path, render_index(cases)):
        changed.append(index_path)
    if write_if_changed(evidence_path, render_evidence_index(cases)):
        changed.append(evidence_path)
    return changed


def main() -> int:
    changed = build()
    if changed:
        for path in changed:
            print(f"已更新 {path.relative_to(ROOT)}")
    else:
        print("索引无需更新。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
