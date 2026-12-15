#!/usr/bin/env python3
"""Shared helpers for the archive's maintenance scripts."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable

import yaml

ROOT = Path(__file__).resolve().parents[1]
BJT = timezone(timedelta(hours=8))
DEFAULT_REPO = "zane-oc/cn-celebrity-public-boycott"

REQUIRED_CASE_SECTIONS = [
    "涉及人物或机构",
    "争议事件",
    "事件发生时间",
    "公开信息来源",
    "可核实事实",
    "媒体报道",
    "网友观点",
    "未经证实或存在争议的说法",
    "公众主要批评内容",
    "公众抵制诉求",
    "公众共识评估及依据",
    "当事人或机构回应",
    "当前状态",
    "最近更新时间",
]

CRITERIA_KEYS = [
    "in_scope",
    "verifiable_event",
    "multiple_channels_negative_feedback",
    "explicit_boycott_expression",
    "sufficient_public_sources",
    "public_consensus_confirmed",
]

SOURCE_KINDS = {
    "primary_document",
    "media_report",
    "subject_statement",
    "subject_statement_reported",
    "commentary",
    "public_discussion",
    "official_data",
    "other",
}

SOURCE_KIND_LABELS = {
    "primary_document": "原始文件",
    "media_report": "媒体报道",
    "subject_statement": "当事人声明",
    "subject_statement_reported": "媒体转引的声明",
    "commentary": "评论/观点",
    "public_discussion": "公开讨论",
    "official_data": "官方数据",
    "other": "其他",
}

CONSENSUS_ASSESSMENTS = {"未形成", "待确认", "已确认"}
CONFIDENCE_LEVELS = {"low", "medium", "high"}
CONFIDENCE_LABELS = {"低": "low", "中": "medium", "高": "high"}

ISSUE_TYPES = {
    "提名": "nomination",
    "证据补充": "evidence",
    "当事人回应": "response",
    "纠错申诉": "correction",
    "状态更新": "status_update",
}

ISSUE_TYPE_LABELS = {
    "nomination": "提名",
    "evidence": "证据补充",
    "response": "当事人回应",
    "correction": "纠错申诉",
    "status_update": "状态更新",
}

ISSUE_REQUIRED_FIELDS = {
    "nomination": [
        "人物或机构",
        "类别",
        "争议事件",
        "事件发生时间",
        "公开来源",
        "可核实事实",
        "公众主要批评",
        "公众抵制表达",
        "公开讨论渠道",
    ],
    "evidence": [
        "关联档案或提名",
        "来源链接",
        "来源发布日期",
        "来源类型",
        "证明内容",
    ],
    "response": [
        "关联档案",
        "回应主体",
        "回应时间",
        "回应链接或全文",
        "回应要点",
        "来源核验",
    ],
    "correction": [
        "原档案或提名链接",
        "需要更正的内容",
        "更正理由与依据",
        "正确信息",
        "相关来源",
        "申请人身份",
    ],
    "status_update": [
        "关联档案",
        "建议状态",
        "状态依据",
        "公开来源",
    ],
}


class GitHubAPIError(RuntimeError):
    """A GitHub API call failed. The token is never included in the message."""

    def __init__(self, status: int, message: str):
        super().__init__(f"GitHub API {status}: {message}")
        self.status = status
        self.message = message


def load_yaml(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def status_config() -> dict[str, dict[str, Any]]:
    data = load_yaml(ROOT / "config" / "statuses.yml")
    return {item["name"]: item for item in data["statuses"]}


def label_config() -> list[dict[str, Any]]:
    data = load_yaml(ROOT / "config" / "labels.yml")
    return list(data["labels"])


def today_bjt() -> date:
    return datetime.now(BJT).date()


def now_bjt() -> datetime:
    return datetime.now(BJT)


def parse_date(value: Any) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip()
    return date.fromisoformat(text[:10])


def iso_date(value: Any) -> str:
    return parse_date(value).isoformat()


def split_front_matter(text: str) -> tuple[str, str]:
    text = text.lstrip("\ufeff")
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        raise ValueError("缺少 YAML front matter 起始分隔线")
    for index in range(1, len(lines)):
        if lines[index].strip() == "---":
            return "\n".join(lines[1:index]), "\n".join(lines[index + 1 :])
    raise ValueError("缺少 YAML front matter 结束分隔线")


def parse_front_matter(text: str) -> tuple[dict[str, Any], str]:
    front, body = split_front_matter(text)
    data = yaml.safe_load(front) or {}
    if not isinstance(data, dict):
        raise ValueError("front matter 必须是 YAML 映射")
    return data, body


def load_case(path: Path) -> dict[str, Any]:
    text = path.read_text(encoding="utf-8")
    data, body = parse_front_matter(text)
    return {"path": path, "meta": data, "body": body, "text": text}


def case_files(kind: str | None = None) -> list[Path]:
    if kind == "record":
        folders = [ROOT / "records"]
    elif kind == "pending":
        folders = [ROOT / "pending"]
    else:
        folders = [ROOT / "records", ROOT / "pending"]
    files: list[Path] = []
    for folder in folders:
        if not folder.exists():
            continue
        for path in sorted(folder.glob("*.md")):
            if path.name.lower() == "readme.md":
                continue
            files.append(path)
    return files


def iter_cases(kind: str | None = None) -> list[dict[str, Any]]:
    cases = []
    for path in case_files(kind):
        try:
            cases.append(load_case(path))
        except Exception as exc:  # validation reports the details
            cases.append({"path": path, "meta": {}, "body": "", "text": "", "error": str(exc)})
    return cases


def section_headings(body: str) -> list[str]:
    return [
        match.group(1).strip()
        for match in re.finditer(r"^##\s+(.+?)\s*$", body, flags=re.MULTILINE)
    ]


def missing_sections(body: str) -> list[str]:
    headings = set(section_headings(body))
    return [name for name in REQUIRED_CASE_SECTIONS if name not in headings]


def extract_urls(text: str) -> list[str]:
    found = re.findall(
        r"https?://[^\s<>()\[\]\"'，。；：！？、）】》」』（【《「『]+",
        text or "",
    )
    cleaned: list[str] = []
    seen: set[str] = set()
    for url in found:
        url = url.rstrip(".,;:!?，。；：！？、）】》」』")
        if url not in seen:
            seen.add(url)
            cleaned.append(url)
    return cleaned


def url_host(value: str) -> str:
    host = (urllib.parse.urlparse(value).hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


def distinct_hosts(urls: Iterable[str]) -> set[str]:
    return {host for host in (url_host(url) for url in urls) if host}


def source_urls(meta: dict[str, Any]) -> list[str]:
    urls: list[str] = []
    for source in meta.get("sources") or []:
        if isinstance(source, dict) and source.get("url"):
            urls.append(str(source["url"]))
    return urls


def strip_markdown_for_links(text: str) -> str:
    text = re.sub(r"```.*?```", "", text, flags=re.DOTALL)
    text = re.sub(r"`[^`]*`", "", text)
    return text


def markdown_internal_links(text: str) -> list[str]:
    text = strip_markdown_for_links(text)
    targets: list[str] = []
    for match in re.finditer(r"!?\[[^\]]*\]\(([^)\n]+)\)", text):
        target = match.group(1).strip()
        if target.startswith("<") and ">" in target:
            target = target[1 : target.index(">")]
        else:
            target = target.split()[0] if target.split() else target
        targets.append(target)
    return targets


def normalize_issue_body(issue_body: str) -> str:
    """Convert rendered Issue Form headings into parseable markdown."""
    return (issue_body or "").replace("\r\n", "\n").replace("\r", "\n")


def parse_issue_fields(issue_body: str) -> dict[str, str]:
    """Parse GitHub Issue Form output of the form ``### Label\\n\\nvalue``."""
    body = normalize_issue_body(issue_body)
    parts = re.split(r"^###\s+(.+?)\s*$", body, flags=re.MULTILINE)
    fields: dict[str, str] = {}
    if len(parts) < 3:
        return fields
    for index in range(1, len(parts) - 1, 2):
        label = parts[index].strip()
        value = parts[index + 1].strip()
        value = re.sub(r"<!--.*?-->", "", value, flags=re.DOTALL).strip()
        if value in {"_No response_", "No response", "None"}:
            value = ""
        fields[label] = value
    return fields


def privacy_findings(text: str) -> list[str]:
    findings: list[str] = []
    patterns = [
        ("疑似身份证号", r"(?<!\d)[1-9]\d{5}(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}[\dXx](?!\d)"),
        ("疑似手机号", r"(?<!\d)1[3-9]\d{9}(?!\d)"),
        ("疑似固定电话", r"(?<!\d)0\d{2,3}-\d{7,8}(?!\d)"),
        ("疑似 GitHub 令牌", r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{30,}\b"),
        ("疑似 GitHub 细粒度令牌", r"\bgithub_pat_[A-Za-z0-9_]{30,}\b"),
    ]
    for label, pattern in patterns:
        if re.search(pattern, text):
            findings.append(label)
    return findings


def label_names(issue: dict[str, Any]) -> list[str]:
    return [label["name"] for label in issue.get("labels", []) if isinstance(label, dict)]


def issue_kind_from_labels(labels: Iterable[str]) -> str | None:
    found = [kind for label, kind in ISSUE_TYPES.items() if label in set(labels)]
    return found[0] if len(found) == 1 else (found[0] if found else None)


def issue_evidence_gaps(kind: str | None, fields: dict[str, str], labels: list[str]) -> list[str]:
    if kind is None:
        return ["未使用项目模板（无法识别议题类型）"]
    gaps: list[str] = []
    for name in ISSUE_REQUIRED_FIELDS.get(kind, []):
        if not fields.get(name, "").strip():
            gaps.append(f"缺少字段：{name}")
    urls = extract_urls("\n".join(fields.values()))
    if kind in {"nomination", "correction", "status_update"}:
        if len(urls) < (2 if kind == "nomination" else 1):
            needed = 2 if kind == "nomination" else 1
            gaps.append(f"至少需要 {needed} 个公开来源链接")
        if kind == "nomination" and len(distinct_hosts(urls)) < 2:
            gaps.append("至少需要两个不同域名/发布机构的独立来源；同一稿件的转载不算独立来源")
    if kind == "evidence":
        if not urls:
            gaps.append("至少需要一个公开来源链接")
    if kind == "response":
        response_body = fields.get("回应链接或全文", "")
        if not urls and len(response_body) < 20:
            gaps.append("需要可公开访问的回应链接，或足够完整的回应全文")
    if kind == "status_update":
        statuses = set(status_config())
        suggested = fields.get("建议状态", "").strip()
        if suggested and suggested not in statuses:
            gaps.append("“建议状态”不在统一状态列表中")
    return gaps


def extract_related_entity(kind: str | None, fields: dict[str, str]) -> str:
    keys = {
        "nomination": ["人物或机构"],
        "evidence": ["关联档案或提名"],
        "response": ["关联档案"],
        "correction": ["原档案或提名链接"],
        "status_update": ["关联档案"],
    }
    for key in keys.get(kind or "", []):
        value = fields.get(key, "").strip()
        if value:
            first_line = value.splitlines()[0].strip()
            return first_line[:120]
    return ""


def canonical_url(url: str) -> str:
    parsed = urllib.parse.urlparse(url.strip())
    query = urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
    filtered = [(k, v) for k, v in query if not k.lower().startswith("utm_")]
    return urllib.parse.urlunparse(
        parsed._replace(query=urllib.parse.urlencode(filtered), fragment="", netloc=parsed.netloc.lower())
    )


def item_hash(title: str, url: str) -> str:
    raw = f"{title.strip().lower()}|{canonical_url(url)}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:20]


def api_request(
    method: str,
    path: str,
    token: str,
    *,
    payload: dict[str, Any] | None = None,
    params: dict[str, Any] | None = None,
    timeout: int = 30,
) -> Any:
    url = "https://api.github.com" + path
    if params:
        url += "?" + urllib.parse.urlencode(params, doseq=True)
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "dsh-go-public-archive-maintainer",
        "Content-Type": "application/json",
    }
    request = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read().decode("utf-8")
            return json.loads(raw) if raw.strip() else None
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            message = json.loads(raw).get("message", raw)
        except Exception:
            message = raw
        raise GitHubAPIError(exc.code, str(message)[:500]) from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"GitHub API 网络错误: {exc.reason}") from exc


def default_repo() -> str:
    return os.environ.get("GITHUB_REPOSITORY", DEFAULT_REPO)


def repo_path(suffix: str) -> str:
    return f"/repos/{default_repo()}{suffix}"


def add_labels(token: str, issue_number: int, names: Iterable[str]) -> None:
    names = list(dict.fromkeys(names))
    if not names:
        return
    api_request("POST", repo_path(f"/issues/{issue_number}/labels"), token, payload={"labels": names})


def remove_label(token: str, issue_number: int, name: str) -> None:
    try:
        api_request(
            "DELETE",
            repo_path(f"/issues/{issue_number}/labels/{urllib.parse.quote(name, safe='')}"),
            token,
        )
    except GitHubAPIError as exc:
        if exc.status != 404:
            raise


def upsert_marker_comment(
    token: str,
    issue_number: int,
    marker: str,
    body: str,
) -> dict[str, Any]:
    """Create or update the maintainer bot comment that contains ``marker``."""
    comments = api_request(
        "GET",
        repo_path(f"/issues/{issue_number}/comments"),
        token,
        params={"per_page": 100},
    ) or []
    for comment in comments:
        user = comment.get("user") or {}
        if marker in (comment.get("body") or "") and user.get("login") in {
            "github-actions[bot]",
            "zane-oc",
        }:
            return api_request(
                "PATCH",
                repo_path(f"/issues/comments/{comment['id']}"),
                token,
                payload={"body": body},
            )
    return api_request(
        "POST",
        repo_path(f"/issues/{issue_number}/comments"),
        token,
        payload={"body": body},
    )


def search_issues(token: str, query: str, per_page: int = 10) -> list[dict[str, Any]]:
    encoded = urllib.parse.quote(query, safe="")
    data = api_request(
        "GET",
        f"/search/issues?q={encoded}&per_page={per_page}",
        token,
    )
    return list((data or {}).get("items") or [])


def get_open_issues(token: str) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    page = 1
    while True:
        batch = api_request(
            "GET",
            repo_path("/issues"),
            token,
            params={"state": "open", "per_page": 100, "page": page},
        ) or []
        issues.extend(item for item in batch if "pull_request" not in item)
        if len(batch) < 100:
            break
        page += 1
        if page > 20:
            break
    return issues


def print_json(data: Any) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2))


def exit_with(message: str, code: int = 1) -> None:
    print(message, file=sys.stderr)
    raise SystemExit(code)
