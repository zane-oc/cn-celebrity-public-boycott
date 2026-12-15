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
FIELDS = ["时间", "地点", "人物", "干了什么"]
MAX_LENGTHS = {"时间": 60, "地点": 100, "人物": 80, "干了什么": 300}


def repo_name() -> str:
    return os.environ.get("GITHUB_REPOSITORY", "zane-oc/cn-celebrity-public-boycott")


def repo_url() -> str:
    return f"https://github.com/{repo_name()}"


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
    remove = [LABEL_ACCEPTED, LABEL_PRIVACY, LABEL_DUPLICATE]
    if LABEL_PENDING in labels:
        remove = [LABEL_ACCEPTED, LABEL_PRIVACY, LABEL_DUPLICATE]
    elif LABEL_PRIVACY in labels:
        remove = [LABEL_ACCEPTED, LABEL_PENDING, LABEL_DUPLICATE]
    elif LABEL_DUPLICATE in labels:
        remove = [LABEL_ACCEPTED, LABEL_PENDING, LABEL_PRIVACY]
    return {
        "action": action,
        "reason": reason,
        "comment": MARKER + "\n" + comment,
        "labels_add": labels,
        "labels_remove": remove,
        "close": close,
        "values": values or {},
    }


def review_issue(body: str, labels: list[str], issue_number: int, readme_text: str) -> dict[str, Any]:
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
                "labels_remove": [LABEL_PENDING, LABEL_PRIVACY, LABEL_DUPLICATE],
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

    return {
        "action": "accepted",
        "reason": "自动审核通过",
        "comment": (
            MARKER
            + f"\n已自动收录到 [README 名单]({repo_url()}/blob/main/README.md)。"
            "自动审核只检查四项字段、长度、隐私和重复，不核实内容真实性。"
        ),
        "labels_add": [LABEL_ACCEPTED],
        "labels_remove": [LABEL_PENDING, LABEL_PRIVACY, LABEL_DUPLICATE],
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
    decision = review_issue(issue.get("body") or "", labels, issue_number, readme_text)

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
