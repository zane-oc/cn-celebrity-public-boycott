#!/usr/bin/env python3
"""Automatically review a four-field nomination and add it to README.md.

Only checks form completeness, basic format, obvious privacy risks and exact
duplicates. It does not verify facts or public consensus.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
README_PATH = ROOT / "README.md"
MARKER = "<!-- auto-accept -->"
START_MARKER = "<!-- LIST:START -->"
END_MARKER = "<!-- LIST:END -->"
LABEL_ACCEPTED = "已自动收录"
LABEL_PENDING = "待补充"
LABEL_DUPLICATE = "重复"
LABEL_PRIVACY = "隐私风险"
LABEL_MANUAL_REVIEW = "待人工审核"
FIELDS = ["时间", "地点", "人物", "干了什么"]
MAX_LENGTHS = {"时间": 60, "地点": 100, "人物": 80, "干了什么": 300}
TAVILY_ENDPOINT = "https://api.tavily.com/search"
ACTION_STOP_CHARS = "的在和与及于为把被将就也都而或等其了着过"


def repo_name() -> str:
    return os.environ.get("GITHUB_REPOSITORY", "zane-oc/cn-celebrity-public-boycott")


def repo_url() -> str:
    return f"https://github.com/{repo_name()}"


def manual_reviewer() -> str:
    return repo_name().split("/", 1)[0]


def clean(value: str) -> str:
    value = re.sub(r"[\u200b-\u200f\u202a-\u202e\ufeff]", "", value or "")
    return re.sub(r"\s+", " ", value).strip()


def normalize_key(value: str) -> str:
    return clean(value).casefold()


def privacy_findings(text: str) -> list[str]:
    patterns = [
        ("身份证号", r"(?<!\d)[1-9]\d{5}(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}[\dXx](?!\d)"),
        ("手机号", r"(?<!\d)1[3-9]\d{9}(?!\d)"),
        ("固定电话", r"(?<!\d)0\d{2,3}-\d{7,8}(?!\d)"),
        ("GitHub 令牌", r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{30,}\b"),
        ("GitHub 令牌", r"\bgithub_pat_[A-Za-z0-9_]{30,}\b"),
    ]
    return [name for name, pattern in patterns if re.search(pattern, text)]


def normalized_text(text: str) -> str:
    return re.sub(r"[\W_]+", "", clean(text), flags=re.UNICODE)


def bigrams(text: str, *, drop_stop_chars: bool = False) -> set[str]:
    value = normalized_text(text)
    if drop_stop_chars:
        value = re.sub(f"[{re.escape(ACTION_STOP_CHARS)}]", "", value)
    if len(value) <= 1:
        return {value} if value else set()
    return {value[index : index + 2] for index in range(len(value) - 1)}


def overlap_ratio(needles: set[str], haystack: set[str]) -> float:
    if not needles:
        return 0.0
    return len(needles & haystack) / len(needles)


def matches_result(values: dict[str, str], result: dict[str, Any]) -> bool:
    """Return True when a search result appears to describe the submitted event."""
    text = normalized_text(f"{result.get('title', '')} {result.get('content', '')}")
    person = normalized_text(values["人物"])
    if not person or person not in text:
        return False
    text_bigrams = {
        text[index : index + 2] for index in range(len(text) - 1)
    }
    action_overlap = overlap_ratio(
        bigrams(values["干了什么"], drop_stop_chars=True),
        text_bigrams,
    )
    location_overlap = overlap_ratio(
        bigrams(values["地点"], drop_stop_chars=True),
        text_bigrams,
    )
    return action_overlap >= 0.2 and location_overlap >= 0.2


def search_tavily(values: dict[str, str]) -> dict[str, Any]:
    """Search Tavily for the four-field event. Returns a normalized result."""
    query = " ".join(values[name] for name in FIELDS)
    payload = {
        "query": query,
        "search_depth": "basic",
        "max_results": 5,
        "country": "china",
        "language": "zh-cn",
        "include_answer": False,
        "include_usage": True,
    }
    headers = {
        "Content-Type": "application/json",
        "User-Agent": "dsh-go-public-archive",
    }
    api_key = os.environ.get("TAVILY_API_KEY", "").strip()
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    else:
        headers["X-Tavily-Access-Mode"] = "keyless"
    request = urllib.request.Request(
        TAVILY_ENDPOINT,
        data=json.dumps(payload).encode("utf-8"),
        method="POST",
        headers=headers,
    )
    try:
        with urllib.request.urlopen(request, timeout=40) as response:
            data = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Tavily HTTP {exc.code}: {raw[:300]}") from exc
    except Exception as exc:
        raise RuntimeError(f"Tavily 请求失败：{type(exc).__name__}: {exc}") from exc

    matched = [
        result
        for result in (data.get("results") or [])
        if matches_result(values, result)
    ]
    if not matched:
        return {"ok": False, "sources": [], "reason": "没有找到与四项内容相符的搜索结果"}
    matched.sort(key=lambda item: float(item.get("score") or 0), reverse=True)
    sources = [
        {
            "title": str(item.get("title") or "未命名来源"),
            "url": str(item.get("url") or ""),
        }
        for item in matched[:2]
        if item.get("url")
    ]
    return {"ok": True, "sources": sources, "reason": "搜索到相符的公开结果"}


def verify_tavily(values: dict[str, str]) -> dict[str, Any]:
    """Adapter used by review_issue; converts search failures into a safe state."""
    try:
        return search_tavily(values)
    except Exception as exc:
        print(f"Tavily 搜索异常：{exc}", file=sys.stderr)
        return {"ok": False, "sources": [], "error": str(exc)}


def parse_form_fields(body: str) -> dict[str, str]:
    body = (body or "").replace("\r\n", "\n").replace("\r", "\n")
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


def table_block(readme_text: str) -> str:
    start = readme_text.find(START_MARKER)
    if start == -1:
        raise ValueError("README.md 缺少名单起始标记")
    end = readme_text.find(END_MARKER, start + len(START_MARKER))
    if end == -1:
        raise ValueError("README.md 缺少名单结束标记")
    return readme_text[start + len(START_MARKER) : end]


def parse_rows(readme_text: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for line in table_block(readme_text).splitlines():
        stripped = line.strip()
        if not stripped.startswith("|"):
            continue
        cells = [cell.strip() for cell in stripped.strip("|").split("|")]
        if len(cells) < 4:
            continue
        if cells[0] == "时间" or set(cells[0]) <= set("-: "):
            continue
        person_cell = cells[2]
        issue_match = re.search(r"<!--\s*issue:(\d+)\s*-->", person_cell)
        person = re.sub(r"<!--\s*issue:\d+\s*-->", "", person_cell).strip()
        rows.append(
            {
                "时间": cells[0],
                "地点": cells[1],
                "人物": person,
                "干了什么": cells[3],
                "issue": int(issue_match.group(1)) if issue_match else None,
            }
        )
    return rows


def display_cell(value: str) -> str:
    return clean(value).replace("|", "｜")


def make_row(time_text: str, place: str, person: str, action: str, issue_number: int) -> str:
    return (
        f"| {display_cell(time_text)} | {display_cell(place)} | "
        f"{display_cell(person)} <!-- issue:{issue_number} --> | {display_cell(action)} |"
    )


def append_row(readme_text: str, row: str) -> str:
    start = readme_text.find(START_MARKER)
    end = readme_text.find(END_MARKER, start + len(START_MARKER))
    if start == -1 or end == -1:
        raise ValueError("README.md 缺少名单区块标记")
    block = table_block(readme_text).strip("\n")
    new_block = block + "\n" + row.strip("\n") + "\n"
    return (
        readme_text[: start + len(START_MARKER)]
        + "\n"
        + new_block
        + readme_text[end:]
    )


def reject(
    action: str,
    reason: str,
    comment: str,
    labels: list[str],
    values: dict[str, str] | None = None,
    *,
    close: bool = False,
) -> dict[str, Any]:
    remove = [LABEL_ACCEPTED, LABEL_PRIVACY, LABEL_DUPLICATE, LABEL_MANUAL_REVIEW]
    if LABEL_MANUAL_REVIEW in labels:
        remove = [LABEL_ACCEPTED, LABEL_PENDING, LABEL_PRIVACY, LABEL_DUPLICATE]
    elif LABEL_PENDING in labels:
        remove = [LABEL_ACCEPTED, LABEL_PRIVACY, LABEL_DUPLICATE, LABEL_MANUAL_REVIEW]
    elif LABEL_PRIVACY in labels:
        remove = [LABEL_ACCEPTED, LABEL_PENDING, LABEL_DUPLICATE, LABEL_MANUAL_REVIEW]
    elif LABEL_DUPLICATE in labels:
        remove = [LABEL_ACCEPTED, LABEL_PENDING, LABEL_PRIVACY, LABEL_MANUAL_REVIEW]
    return {
        "action": action,
        "reason": reason,
        "comment": MARKER + "\n" + comment,
        "labels_add": labels,
        "labels_remove": remove,
        "close": close,
        "values": values or {},
    }


def review_issue(
    body: str,
    labels: list[str],
    issue_number: int,
    readme_text: str,
    verify_event: Any,
) -> dict[str, Any]:
    if LABEL_ACCEPTED in labels:
        return {
            "action": "skip",
            "reason": "已自动收录",
            "comment": "",
            "labels_add": [],
            "labels_remove": [],
            "close": False,
            "values": {},
        }

    raw_fields = parse_form_fields(body)
    values = {name: clean(raw_fields.get(name, "")) for name in FIELDS}
    missing = [name for name in FIELDS if not values[name]]
    if missing:
        return reject(
            "reject",
            "缺少字段",
            "未通过自动审核：缺少 " + "、".join(f"“{name}”" for name in missing) + "。请直接编辑本 Issue 补全，保存后会自动重新尝试。",
            [LABEL_PENDING],
            values,
        )

    too_long = [name for name in FIELDS if len(values[name]) > MAX_LENGTHS[name]]
    if too_long:
        limits = "、".join(f"“{name}”最多 {MAX_LENGTHS[name]} 字" for name in too_long)
        return reject(
            "reject",
            "字段过长",
            "未通过自动审核：" + limits + "。请编辑后重试。",
            [LABEL_PENDING],
            values,
        )

    if not re.search(r"\d", values["时间"]):
        return reject(
            "reject",
            "时间不具体",
            "未通过自动审核：时间需要包含具体日期或数字，例如 `2026-06-17` 或 `2026年6月17日`。请编辑后重试。",
            [LABEL_PENDING],
            values,
        )

    combined = " ".join(values.values())
    if re.search(r"https?://|www\.", combined, flags=re.IGNORECASE):
        return reject(
            "reject",
            "含网址",
            "未通过自动审核：时间、地点、人物、干了什么中不要填写网址。请只填四项内容后重试。",
            [LABEL_PENDING],
            values,
        )

    findings = sorted(set(privacy_findings(combined)))
    if findings:
        return reject(
            "privacy",
            "疑似隐私信息",
            "未通过自动审核：内容疑似包含" + "、".join(findings) + "。请编辑删除这些信息后再提交；不要在本 Issue 中重复填写。",
            [LABEL_PRIVACY],
            values,
        )

    key = tuple(normalize_key(values[name]) for name in FIELDS)
    for row in parse_rows(readme_text):
        row_key = tuple(normalize_key(row[name]) for name in FIELDS)
        if row_key != key:
            continue
        if row["issue"] == issue_number:
            return {
                "action": "accepted_existing",
                "reason": "本 Issue 已收录",
                "comment": (
                    MARKER
                    + f"\n已收录到 [README 名单]({repo_url()}/blob/main/README.md)，无需重复提交。"
                ),
                "labels_add": [LABEL_ACCEPTED],
                "labels_remove": [LABEL_PENDING, LABEL_PRIVACY, LABEL_DUPLICATE, LABEL_MANUAL_REVIEW],
                "close": True,
                "values": values,
            }
        return reject(
            "duplicate",
            f"与 Issue #{row['issue']} 重复",
            (
                f"与已有条目重复：[#{row['issue']}]({repo_url()}/issues/{row['issue']})。"
                "不再重复收录，本 Issue 自动关闭。"
            ),
            [LABEL_DUPLICATE],
            values,
            close=True,
        )

    verification = verify_event(values)
    if not verification.get("ok"):
        if verification.get("error"):
            detail = "自动搜索暂时不可用"
            reason = "自动搜索暂时不可用，转人工审核"
        else:
            detail = "没有搜索到与“时间、地点、人物、干了什么”相符的公开结果"
            reason = "未找到相符公开结果，转人工审核"
        decision = reject(
            "manual_review",
            reason,
            f"未通过自动审核：{detail}，已转人工审核，暂不收录。请 @{manual_reviewer()} 人工检查本 Issue。",
            [LABEL_MANUAL_REVIEW],
            values,
        )
        decision["assignees"] = [manual_reviewer()]
        return decision

    evidence_lines = []
    for source in verification.get("sources", [])[:2]:
        title = str(source.get("title") or "搜索来源").replace("[", "【").replace("]", "】")
        url = str(source.get("url") or "")
        if url:
            evidence_lines.append(f"- [{title}]({url})")
    evidence = "\n".join(evidence_lines)
    if evidence:
        evidence = "\n搜索依据：\n" + evidence

    return {
        "action": "accepted",
        "reason": "自动审核通过",
        "comment": (
            MARKER
            + f"\n已自动收录到 [README 名单]({repo_url()}/blob/main/README.md)。"
            + evidence
            + "\n自动审核检查四项字段、格式、隐私、重复，并通过 Tavily 搜索核对；不保证内容完全真实。"
        ),
        "labels_add": [LABEL_ACCEPTED],
        "labels_remove": [LABEL_PENDING, LABEL_PRIVACY, LABEL_DUPLICATE, LABEL_MANUAL_REVIEW],
        "close": True,
        "values": values,
        "row": make_row(
            values["时间"],
            values["地点"],
            values["人物"],
            values["干了什么"],
            issue_number,
        ),
    }


def api_request(method: str, path: str, token: str, payload: dict[str, Any] | None = None) -> Any:
    url = "https://api.github.com" + path
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=data,
        method=method,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "dsh-go-simple-archive",
            "Content-Type": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            raw = response.read().decode("utf-8")
            return json.loads(raw) if raw.strip() else None
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"GitHub API {exc.code}: {raw[:300]}") from exc


def fetch_issue(token: str, issue_number: int) -> dict[str, Any]:
    return api_request("GET", f"/repos/{repo_name()}/issues/{issue_number}", token)


def apply_labels(token: str, issue_number: int, add: list[str], remove: list[str]) -> None:
    add = list(dict.fromkeys(add))
    if add:
        api_request(
            "POST",
            f"/repos/{repo_name()}/issues/{issue_number}/labels",
            token,
            {"labels": add},
        )
    for label in dict.fromkeys(remove):
        try:
            api_request(
                "DELETE",
                f"/repos/{repo_name()}/issues/{issue_number}/labels/{urllib.parse.quote(label, safe='')}",
                token,
            )
        except RuntimeError as exc:
            if "404" not in str(exc):
                raise


def upsert_comment(token: str, issue_number: int, comment: str) -> None:
    comments = api_request(
        "GET",
        f"/repos/{repo_name()}/issues/{issue_number}/comments?per_page=100",
        token,
    ) or []
    for item in comments:
        user = (item.get("user") or {}).get("login")
        if MARKER in (item.get("body") or "") and user in {"github-actions[bot]", "zane-oc"}:
            api_request(
                "PATCH",
                f"/repos/{repo_name()}/issues/comments/{item['id']}",
                token,
                {"body": comment},
            )
            return
    api_request(
        "POST",
        f"/repos/{repo_name()}/issues/{issue_number}/comments",
        token,
        {"body": comment},
    )


def finalize(token: str, issue_number: int, decision: dict[str, Any]) -> None:
    action = decision.get("action")
    if action == "skip":
        print(f"Issue #{issue_number}: 已收录，跳过。")
        return
    apply_labels(
        token,
        issue_number,
        decision.get("labels_add", []),
        decision.get("labels_remove", []),
    )
    if decision.get("comment"):
        upsert_comment(token, issue_number, decision["comment"])
    if decision.get("assignees"):
        api_request(
            "PATCH",
            f"/repos/{repo_name()}/issues/{issue_number}",
            token,
            {"assignees": decision["assignees"]},
        )
    if decision.get("close"):
        api_request(
            "PATCH",
            f"/repos/{repo_name()}/issues/{issue_number}",
            token,
            {"state": "closed", "state_reason": "completed"},
        )
    print(f"Issue #{issue_number}: {action} — {decision.get('reason', '')}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--finalize", metavar="DECISION_JSON", help="应用审核结果：标签、评论、关闭 Issue")
    parser.add_argument("--decision-file", default=os.environ.get("DECISION_FILE", "/tmp/auto_accept_decision.json"))
    args = parser.parse_args()

    token = os.environ.get("GITHUB_TOKEN", "")
    if not token:
        print("缺少 GITHUB_TOKEN", file=sys.stderr)
        return 2
    issue_raw = os.environ.get("ISSUE_NUMBER", "")
    if not issue_raw.isdigit():
        print("缺少有效的 ISSUE_NUMBER", file=sys.stderr)
        return 2
    issue_number = int(issue_raw)

    if args.finalize:
        with open(args.finalize, "r", encoding="utf-8") as fh:
            decision = json.load(fh)
        finalize(token, issue_number, decision)
        return 0

    issue = fetch_issue(token, issue_number)
    labels = [label["name"] for label in issue.get("labels", []) if isinstance(label, dict)]
    if not README_PATH.exists():
        print("README.md 不存在", file=sys.stderr)
        return 1
    readme_text = README_PATH.read_text(encoding="utf-8")
    decision = review_issue(
        issue.get("body") or "",
        labels,
        issue_number,
        readme_text,
        verify_tavily,
    )

    if decision["action"] == "accepted":
        README_PATH.write_text(append_row(readme_text, decision["row"]), encoding="utf-8")
        print(f"Issue #{issue_number}: 自动审核通过，写入 README.md")
    elif decision["action"] == "accepted_existing":
        print(f"Issue #{issue_number}: README.md 中已有该 Issue，补全标签并关闭")
    elif decision["action"] == "skip":
        print(f"Issue #{issue_number}: 已自动收录，跳过")
    else:
        print(f"Issue #{issue_number}: {decision['action']} — {decision['reason']}")

    Path(args.decision_file).write_text(
        json.dumps(decision, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
