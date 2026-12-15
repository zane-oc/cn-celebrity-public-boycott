#!/usr/bin/env python3
"""Validate archive structure, case files, links, templates and privacy patterns."""

from __future__ import annotations

import re
import sys
import urllib.parse
from pathlib import Path
from typing import Any

import yaml

from common import (
    CONFIDENCE_LEVELS,
    CONSENSUS_ASSESSMENTS,
    CRITERIA_KEYS,
    REQUIRED_CASE_SECTIONS,
    ROOT,
    SOURCE_KINDS,
    case_files,
    distinct_hosts,
    extract_urls,
    label_config,
    load_case,
    markdown_internal_links,
    missing_sections,
    parse_date,
    privacy_findings,
    status_config,
    today_bjt,
    url_host,
)

REQUIRED_PATHS = [
    "README.md",
    "INDEX.md",
    "LICENSE",
    "CONTENT-LICENSE.md",
    "CONTRIBUTING.md",
    "CODE_OF_CONDUCT.md",
    "SECURITY.md",
    "MAINTAINERS.md",
    "records/README.md",
    "pending/README.md",
    "evidence/README.md",
    "evidence/index.md",
    "templates/record-template.md",
    "templates/nomination-template.md",
    "templates/correction-template.md",
    "docs/rules.md",
    "docs/review-standard.md",
    "docs/consensus-methodology.md",
    "docs/evidence-standard.md",
    "docs/status-workflow.md",
    "docs/privacy-safety.md",
    "docs/corrections.md",
    "docs/automation.md",
    "docs/maintenance.md",
    "config/statuses.yml",
    "config/labels.yml",
    "config/monitor.yml",
    ".github/ISSUE_TEMPLATE/config.yml",
    ".github/ISSUE_TEMPLATE/01-nomination.yml",
    ".github/ISSUE_TEMPLATE/02-evidence.yml",
    ".github/ISSUE_TEMPLATE/03-response.yml",
    ".github/ISSUE_TEMPLATE/04-correction.yml",
    ".github/ISSUE_TEMPLATE/05-status-update.yml",
    ".github/workflows/repo-check.yml",
    ".github/workflows/issue-triage.yml",
    ".github/workflows/daily-monitor.yml",
    ".github/workflows/weekly-report.yml",
    ".github/workflows/link-check.yml",
    "scripts/validate_repo.py",
    "scripts/build_index.py",
    "scripts/issue_triage.py",
    "scripts/monitor_public.py",
    "scripts/weekly_report.py",
    "scripts/check_external_links.py",
]

REQUIRED_FRONT_MATTER = [
    "id",
    "title",
    "type",
    "status",
    "subjects",
    "event_date",
    "first_recorded",
    "last_updated",
    "next_review",
    "consensus",
    "criteria",
    "sources",
    "correction_log",
]

SOURCE_REQUIRED = [
    "id",
    "title",
    "publisher",
    "url",
    "published_at",
    "accessed_at",
    "kind",
    "supports",
]

ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{2,80}$")
COLOR_RE = re.compile(r"^[0-9a-fA-F]{6}$")


class Checker:
    def __init__(self) -> None:
        self.errors: list[str] = []
        self.warnings: list[str] = []
        self.stats = {"records": 0, "pending": 0, "sources": 0}

    def error(self, message: str) -> None:
        self.errors.append(message)

    def warn(self, message: str) -> None:
        self.warnings.append(message)


def check_required_paths(checker: Checker) -> None:
    for rel in REQUIRED_PATHS:
        path = ROOT / rel
        if not path.exists():
            checker.error(f"缺少必需文件或目录：{rel}")
    for rel in ["records", "pending", "evidence", "templates", "docs", "config", "scripts", "tests", "reports", ".github/ISSUE_TEMPLATE", ".github/workflows"]:
        if not (ROOT / rel).is_dir():
            checker.error(f"缺少必需目录：{rel}")
    if not (ROOT / "LICENSE").read_text(encoding="utf-8").startswith("MIT License"):
        checker.error("LICENSE 应为 MIT 许可文本")


def check_labels(checker: Checker) -> set[str]:
    labels = label_config()
    names: set[str] = set()
    for index, label in enumerate(labels):
        if not isinstance(label, dict):
            checker.error(f"config/labels.yml 第 {index + 1} 项不是映射")
            continue
        name = label.get("name")
        if not name:
            checker.error(f"config/labels.yml 第 {index + 1} 项缺少 name")
            continue
        if name in names:
            checker.error(f"config/labels.yml 标签重复：{name}")
        names.add(name)
        if not COLOR_RE.fullmatch(str(label.get("color", ""))):
            checker.error(f"config/labels.yml 标签 {name} 的 color 必须是 6 位十六进制")
        if not str(label.get("description", "")).strip():
            checker.warn(f"config/labels.yml 标签 {name} 缺少 description")
    return names


def check_statuses(checker: Checker) -> dict[str, dict[str, Any]]:
    statuses = status_config()
    for required in [
        "待审核",
        "公众不满",
        "抵制共识待确认",
        "抵制中",
        "争议回应",
        "争议缓和",
        "已更正",
    ]:
        if required not in statuses:
            checker.error(f"config/statuses.yml 缺少统一状态：{required}")
    for name, item in statuses.items():
        if item.get("path") not in {"pending", "records"}:
            checker.error(f"config/statuses.yml 状态 {name} 的 path 必须为 pending 或 records")
    return statuses


def _check_date_field(checker: Checker, meta: dict[str, Any], key: str, prefix: str) -> None:
    value = meta.get(key)
    if value is None:
        return
    try:
        parse_date(value)
    except Exception:
        checker.error(f"{prefix}：{key} 不是合法的 ISO 日期（YYYY-MM-DD）")


def check_case_file(checker: Checker, path: Path, statuses: dict[str, dict[str, Any]]) -> None:
    rel = path.relative_to(ROOT).as_posix()
    prefix = rel
    try:
        case = load_case(path)
    except Exception as exc:
        checker.error(f"{prefix}：无法解析 front matter：{exc}")
        return
    meta = case["meta"]
    body = case["body"]
    text = case["text"]

    for key in REQUIRED_FRONT_MATTER:
        if key not in meta:
            checker.error(f"{prefix}：front matter 缺少 {key}")

    case_id = str(meta.get("id", ""))
    if not ID_RE.fullmatch(case_id):
        checker.error(f"{prefix}：id 必须为 3-81 位小写字母、数字、连字符")
    if path.stem != case_id and meta.get("id"):
        checker.error(f"{prefix}：文件名必须与 id 一致（{case_id}）")

    expected_type = "record" if path.parent.name == "records" else "pending"
    if meta.get("type") != expected_type:
        checker.error(f"{prefix}：type 必须为 {expected_type}（与所在目录一致）")
    if expected_type == "record":
        checker.stats["records"] += 1
    else:
        checker.stats["pending"] += 1

    status = meta.get("status")
    if status not in statuses:
        checker.error(f"{prefix}：未知状态 {status!r}")
    else:
        allowed_path = statuses[status].get("path")
        if allowed_path != path.parent.name:
            checker.error(f"{prefix}：状态 {status} 只能用于 {allowed_path}/，不能放在 {path.parent.name}/")

    if not str(meta.get("title", "")).strip():
        checker.error(f"{prefix}：title 不能为空")
    subjects = meta.get("subjects")
    if not isinstance(subjects, list) or not subjects or not all(str(s).strip() for s in subjects):
        checker.error(f"{prefix}：subjects 必须是非空列表")

    for key in ["event_date", "first_recorded", "last_updated", "next_review"]:
        _check_date_field(checker, meta, key, prefix)
    try:
        event_date = parse_date(meta["event_date"])
        first_recorded = parse_date(meta["first_recorded"])
        last_updated = parse_date(meta["last_updated"])
        next_review = parse_date(meta["next_review"])
        if first_recorded > last_updated:
            checker.error(f"{prefix}：first_recorded 不能晚于 last_updated")
        if event_date > last_updated:
            checker.error(f"{prefix}：event_date 不能晚于 last_updated")
        if next_review < last_updated:
            checker.error(f"{prefix}：next_review 不能早于 last_updated")
        if last_updated > today_bjt():
            checker.error(f"{prefix}：last_updated 不能晚于今天")
        if next_review < today_bjt() and status not in {"已更正"}:
            checker.warn(f"{prefix}：下次复核日期已到期（{next_review}）")
    except Exception:
        pass

    consensus = meta.get("consensus")
    if not isinstance(consensus, dict):
        checker.error(f"{prefix}：consensus 必须是映射")
        consensus = {}
    else:
        if consensus.get("assessment") not in CONSENSUS_ASSESSMENTS:
            checker.error(f"{prefix}：consensus.assessment 必须为 未形成/待确认/已确认")
        confidence = str(consensus.get("confidence", "")).lower()
        if confidence not in CONFIDENCE_LEVELS:
            checker.error(f"{prefix}：consensus.confidence 必须为 low/medium/high")
        if not str(consensus.get("summary", "")).strip():
            checker.error(f"{prefix}：consensus.summary 不能为空")
        if consensus.get("assessment") == "已确认" and confidence == "low":
            checker.error(f"{prefix}：已确认的共识不能使用 low 信心水平")

    criteria = meta.get("criteria")
    if not isinstance(criteria, dict):
        checker.error(f"{prefix}：criteria 必须是映射")
        criteria = {}
    else:
        for key in CRITERIA_KEYS:
            if key not in criteria:
                checker.error(f"{prefix}：criteria 缺少 {key}")
            elif criteria[key] not in (True, False, "部分"):
                checker.error(f"{prefix}：criteria.{key} 必须为 true、false 或 部分")

    if expected_type == "record":
        if status != "已更正":
            for key in CRITERIA_KEYS:
                if criteria.get(key) is not True:
                    checker.error(f"{prefix}：正式档案的 criteria.{key} 必须为 true（当前 {criteria.get(key)!r}）")
            if consensus.get("assessment") != "已确认":
                checker.error(f"{prefix}：正式档案的 consensus.assessment 必须为 已确认")
            if str(consensus.get("confidence", "")).lower() not in {"medium", "high"}:
                checker.error(f"{prefix}：正式档案的信心水平必须为中或高")
        correction_log = meta.get("correction_log")
        if status == "已更正":
            if not isinstance(correction_log, list) or not correction_log:
                checker.error(f"{prefix}：已更正档案必须有非空 correction_log")
            if "不再构成" not in body and "更正" not in body:
                checker.error(f"{prefix}：已更正档案的正文必须说明更正内容和当前认定")
    else:
        if consensus.get("assessment") == "已确认":
            checker.error(f"{prefix}：待审核提名不能标记 consensus.assessment 为 已确认")
        if criteria.get("public_consensus_confirmed") is True:
            checker.error(f"{prefix}：待审核提名不能确认 public_consensus_confirmed")
        if all(criteria.get(key) is True for key in CRITERIA_KEYS):
            checker.warn(f"{prefix}：六项条件均为 true 但仍在 pending/；请人工确认是否遗漏升级")

    correction_log = meta.get("correction_log")
    if correction_log is not None and not isinstance(correction_log, list):
        checker.error(f"{prefix}：correction_log 必须是列表")

    sources = meta.get("sources")
    if not isinstance(sources, list):
        checker.error(f"{prefix}：sources 必须是列表")
        sources = []
    else:
        min_sources = 3 if expected_type == "record" else 2
        if len(sources) < min_sources:
            checker.error(f"{prefix}：至少需要 {min_sources} 条来源")
        source_ids: set[str] = set()
        urls: list[str] = []
        publishers: set[str] = set()
        for index, source in enumerate(sources):
            sprefix = f"{prefix}：sources[{index}]"
            if not isinstance(source, dict):
                checker.error(f"{sprefix} 不是映射")
                continue
            for key in SOURCE_REQUIRED:
                if key not in source or source[key] in (None, "", []):
                    checker.error(f"{sprefix} 缺少 {key}")
            sid = str(source.get("id", ""))
            if sid:
                if sid in source_ids:
                    checker.error(f"{sprefix} 的 id 重复：{sid}")
                source_ids.add(sid)
            kind = source.get("kind")
            if kind not in SOURCE_KINDS:
                checker.error(f"{sprefix} 的 kind 无效：{kind!r}")
            url = str(source.get("url", ""))
            parsed = urllib.parse.urlparse(url)
            if parsed.scheme not in {"http", "https"} or not parsed.netloc:
                checker.error(f"{sprefix} 的 url 必须是公开的 http(s) 地址")
            else:
                urls.append(url)
            for key in ["published_at", "accessed_at"]:
                try:
                    parse_date(source.get(key))
                except Exception:
                    checker.error(f"{sprefix} 的 {key} 不是合法日期")
            publisher = str(source.get("publisher", "")).strip()
            if publisher:
                publishers.add(publisher)
            supports = source.get("supports")
            if not isinstance(supports, list) or not supports:
                checker.error(f"{sprefix} 的 supports 必须是非空列表")
            if sid and f"[{sid}]" not in body:
                checker.warn(f"{prefix}：来源 {sid} 未在正文中以 [{sid}] 引用")
        checker.stats["sources"] += len(sources)
        if len(urls) >= 2 and len(distinct_hosts(urls)) < 2:
            checker.error(f"{prefix}：来源必须来自至少两个不同域名/发布主体，不能只列同一网站的转载")
        if len(publishers) < 2 and len(sources) >= 2:
            checker.error(f"{prefix}：来源至少应有两个不同发布者")
    missing = missing_sections(body)
    for section in missing:
        checker.error(f"{prefix}：缺少必需章节“## {section}”")
    if len(missing) < len(REQUIRED_CASE_SECTIONS):
        for section in REQUIRED_CASE_SECTIONS:
            pattern = rf"^##\s+{re.escape(section)}\s*$"
            match = re.search(pattern, body, flags=re.MULTILINE)
            if match:
                tail = body[match.end() :]
                next_heading = re.search(r"^##\s+", tail, flags=re.MULTILINE)
                content = tail[: next_heading.start()] if next_heading else tail
                if not content.strip():
                    checker.error(f"{prefix}：章节“{section}”为空")

    for finding in privacy_findings(text):
        checker.error(f"{prefix}：检测到{finding}，请删除或脱敏")

    if not body.strip():
        checker.error(f"{prefix}：正文为空")


def check_case_files(checker: Checker, statuses: dict[str, dict[str, Any]]) -> None:
    for path in case_files():
        check_case_file(checker, path, statuses)


def check_markdown_links(checker: Checker) -> None:
    skip_dirs = {"templates", ".github"}
    for path in sorted(ROOT.rglob("*.md")):
        rel_parts = path.relative_to(ROOT).parts
        if any(part in skip_dirs for part in rel_parts):
            continue
        if ".git" in rel_parts:
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        for target in markdown_internal_links(text):
            if not target:
                continue
            lowered = target.lower()
            if lowered.startswith(("http://", "https://", "mailto:", "#")):
                continue
            if target.startswith("data:"):
                continue
            clean = target.split("#", 1)[0].split("?", 1)[0]
            clean = urllib.parse.unquote(clean)
            if not clean:
                continue
            if "<" in clean or ">" in clean or "{{" in clean:
                checker.warn(f"{path.relative_to(ROOT)}：跳过含占位符的链接 {target}")
                continue
            if clean.startswith("/"):
                candidate = ROOT / clean.lstrip("/")
            else:
                candidate = path.parent / clean
            if not candidate.exists():
                checker.error(f"{path.relative_to(ROOT)}：内部链接不存在：{target}")


def check_yaml_files(checker: Checker, known_labels: set[str]) -> None:
    yaml_files = []
    for folder in [ROOT / "config", ROOT / ".github" / "ISSUE_TEMPLATE", ROOT / ".github" / "workflows"]:
        if folder.exists():
            for path in sorted(folder.glob("*.yml")):
                yaml_files.append(path)
    for path in yaml_files:
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8"))
        except Exception as exc:
            checker.error(f"{path.relative_to(ROOT)}：YAML 解析失败：{exc}")
            continue
        if path.parent.name == "ISSUE_TEMPLATE" and path.name != "config.yml":
            if not isinstance(data, dict):
                checker.error(f"{path.relative_to(ROOT)}：Issue 模板必须是映射")
                continue
            for key in ["name", "description", "body"]:
                if key not in data:
                    checker.error(f"{path.relative_to(ROOT)}：Issue 模板缺少 {key}")
            labels = data.get("labels") or []
            if not isinstance(labels, list):
                checker.error(f"{path.relative_to(ROOT)}：labels 必须是列表")
                labels = []
            for label in labels:
                if label not in known_labels:
                    checker.error(f"{path.relative_to(ROOT)}：引用了未在 config/labels.yml 中定义的标签 {label}")
            seen_ids: set[str] = set()
            for field in data.get("body") or []:
                if not isinstance(field, dict):
                    continue
                if field.get("type") == "markdown":
                    continue
                field_id = field.get("id")
                if not field_id:
                    checker.error(f"{path.relative_to(ROOT)}：表单字段缺少 id")
                elif field_id in seen_ids:
                    checker.error(f"{path.relative_to(ROOT)}：表单字段 id 重复：{field_id}")
                seen_ids.add(str(field_id))
                attributes = field.get("attributes") or {}
                if not isinstance(attributes, dict) or not str(attributes.get("label", "")).strip():
                    checker.error(f"{path.relative_to(ROOT)}：字段 {field_id} 缺少 label")
        if path.parent.name == "workflows":
            if not isinstance(data, dict) or "jobs" not in data:
                checker.error(f"{path.relative_to(ROOT)}：工作流缺少 jobs")
            elif "permissions" not in data:
                checker.warn(f"{path.relative_to(ROOT)}：工作流未显式声明 permissions")


def check_scripts_compile(checker: Checker) -> None:
    for path in sorted((ROOT / "scripts").glob("*.py")):
        try:
            compile(path.read_text(encoding="utf-8"), str(path), "exec")
        except SyntaxError as exc:
            checker.error(f"{path.relative_to(ROOT)}：Python 语法错误：{exc}")
    workflow_names = {path.name for path in (ROOT / ".github" / "workflows").glob("*.yml")}
    for stage in ["checkout", "setup-python"]:
        if not any(stage in (ROOT / ".github" / "workflows" / name).read_text(encoding="utf-8") for name in workflow_names):
            checker.warn(f"工作流中未发现 {stage} 步骤")


def main() -> int:
    checker = Checker()
    check_required_paths(checker)
    known_labels = check_labels(checker)
    statuses = check_statuses(checker)
    check_case_files(checker, statuses)
    check_markdown_links(checker)
    check_yaml_files(checker, known_labels)
    check_scripts_compile(checker)

    print("仓库校验结果")
    print(f"  正式档案: {checker.stats['records']}")
    print(f"  待审核提名: {checker.stats['pending']}")
    print(f"  来源条目: {checker.stats['sources']}")
    if checker.warnings:
        print(f"警告 {len(checker.warnings)} 条:")
        for warning in checker.warnings:
            print(f"  WARN {warning}")
    if checker.errors:
        print(f"错误 {len(checker.errors)} 条:")
        for error in checker.errors:
            print(f"  ERROR {error}")
        return 1
    print("通过：未发现阻断性错误。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
