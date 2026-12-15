#!/usr/bin/env python3
"""Scan explicitly configured public RSS feeds for possible new clues.

Only creates an unverified lead issue. It never edits records, never labels a
person as boycotted, and never treats an item as a confirmed event.
"""

from __future__ import annotations

import argparse
import html
import json
import os
import re
import sys
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from common import (
    BJT,
    ROOT,
    add_labels,
    api_request,
    default_repo,
    item_hash,
    load_yaml,
    now_bjt,
    repo_path,
    search_issues,
)

STATE_PATH = ROOT / "data" / "monitor-state.json"
USER_AGENT = "dsh-go-public-archive-monitor/1.0 (+https://github.com/zane-oc/cn-celebrity-public-boycott)"


def strip_html(value: str | None) -> str:
    text = html.unescape(value or "")
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def fetch_feed(url: str, timeout: int = 25) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml, */*"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read()


def parse_feed_datetime(text: str | None) -> datetime | None:
    value = " ".join((text or "").split())
    if not value:
        return None
    dt: datetime | None = None
    from email.utils import parsedate_to_datetime

    try:
        dt = parsedate_to_datetime(value)
    except Exception:
        dt = None
    if dt is None:
        match = re.match(
            r"^(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2}:\d{2})(?:\.\d+)?\s*(Z|[+-]\d{2}:?\d{2})?$",
            value,
        )
        if match:
            date_part, time_part, tz_part = match.groups()
            tz_part = tz_part or "UTC"
            if tz_part == "Z":
                tz_part = "+00:00"
            elif re.fullmatch(r"[+-]\d{4}", tz_part):
                tz_part = tz_part[:3] + ":" + tz_part[3:]
            try:
                dt = datetime.fromisoformat(f"{date_part}T{time_part}{tz_part}")
            except ValueError:
                dt = None
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(BJT)


def _child_text(element: ET.Element, names: set[str]) -> str:
    for child in list(element):
        tag = child.tag.rsplit("}", 1)[-1]
        if tag in names and (child.text or "").strip():
            return (child.text or "").strip()
    return ""


def _entry_link(element: ET.Element) -> str:
    for child in list(element):
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "link":
            href = child.attrib.get("href")
            if href:
                return href.strip()
            if (child.text or "").strip():
                return (child.text or "").strip()
    return ""


def parse_feed(content: bytes, feed_name: str) -> list[dict[str, Any]]:
    root = ET.fromstring(content)
    entries: list[dict[str, Any]] = []
    for element in root.iter():
        tag = element.tag.rsplit("}", 1)[-1]
        if tag not in {"item", "entry"}:
            continue
        title = strip_html(_child_text(element, {"title"}))
        link = _entry_link(element)
        summary = strip_html(
            _child_text(element, {"description", "summary", "content"})
        )
        published = _child_text(element, {"pubDate", "published", "updated", "date"})
        if not title or not link:
            continue
        entries.append(
            {
                "title": title,
                "url": link,
                "summary": summary,
                "published_raw": published,
                "feed": feed_name,
            }
        )
    return entries


def is_candidate(entry: dict[str, Any], config: dict[str, Any]) -> bool:
    text = f"{entry['title']} {entry.get('summary', '')}".casefold()
    negation_phrases = (
        "没有抵制",
        "未抵制",
        "不抵制",
        "无抵制",
        "否认抵制",
        "并非抵制",
        "不必抵制",
        "拒绝抵制",
    )
    if any(phrase in text for phrase in negation_phrases):
        return False
    if any(term.casefold() in text for term in config.get("exclude_terms", [])):
        return False
    if not any(term.casefold() in text for term in config.get("boycott_terms", [])):
        return False
    return any(term.casefold() in text for term in config.get("entertainment_terms", []))


def load_state() -> dict[str, Any]:
    if not STATE_PATH.exists():
        return {"version": 1, "seen": {}}
    try:
        state = json.loads(STATE_PATH.read_text(encoding="utf-8"))
        if not isinstance(state.get("seen"), dict):
            state["seen"] = {}
        return state
    except Exception:
        print("监控状态文件损坏，将从空状态开始（可能重复提示旧线索）。", file=sys.stderr)
        return {"version": 1, "seen": {}}


def save_state(state: dict[str, Any]) -> None:
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    STATE_PATH.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def render_batch(candidates: list[dict[str, Any]], date_label: str) -> str:
    lines = [
        "> **自动监控线索，未经核实，不构成收录、事实认定、公众共识认定或对任何人的指控。** "
        "标题来自原始订阅源，可能夸张、失实或不完整。请维护者按项目规则独立核查后再决定是否建立/更新档案。",
        "",
        "## 新线索",
        "",
    ]
    for index, item in enumerate(candidates, start=1):
        date = item.get("published_at") or "日期不详"
        lines.append(
            f"{index}. [{item['title']}]({item['url']}) — {item.get('feed', '')} · {date}"
        )
    lines.extend(
        [
            "",
            "## 处理提示",
            "",
            "- 先检查是否与现有 `pending/`、`records/` 或既有 Issue 重复；",
            "- 检查原始来源是否可靠、是否转载、是否有上下文和当事人回应；",
            "- 自动词匹配不等于已确认的公众抵制，不得据此直接收录；",
            "- 无可核实线索的可关闭，并在关闭原因中说明。",
            f"- 扫描日期：{date_label}（Asia/Shanghai）",
            "",
        ]
    )
    return "\n".join(lines)


def publish_candidates(
    token: str,
    candidates: list[dict[str, Any]],
    date_label: str,
) -> None:
    repo = default_repo()
    title = f"【线索待核查】公开信息监控 {date_label}"
    try:
        existing = search_issues(
            token,
            f'repo:{repo} is:issue is:open in:title "{title}"',
            per_page=5,
        )
    except Exception as exc:
        print(f"查找既有监控 Issue 失败：{exc}", file=sys.stderr)
        existing = []
    issue = next((item for item in existing if item.get("title") == title), None)
    body = render_batch(candidates, date_label)
    if issue:
        api_request(
            "POST",
            repo_path(f"/issues/{issue['number']}/comments"),
            token,
            payload={"body": body},
        )
        add_labels(token, int(issue["number"]), ["线索待核查"])
        print(f"已在 Issue #{issue['number']} 追加 {len(candidates)} 条线索")
    else:
        created = api_request(
            "POST",
            repo_path("/issues"),
            token,
            payload={"title": title, "body": body, "labels": ["线索待核查"]},
        )
        print(f"已创建 Issue #{created['number']}，包含 {len(candidates)} 条线索")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="只打印，不创建 Issue，也不更新状态")
    parser.add_argument("--max-age-days", type=int, default=None)
    args = parser.parse_args()

    config = load_yaml(ROOT / "config" / "monitor.yml")
    max_age = int(args.max_age_days if args.max_age_days is not None else config.get("max_age_days", 14))
    now = now_bjt()
    state = load_state()
    seen: dict[str, str] = state.setdefault("seen", {})
    cutoff = now - timedelta(days=max_age)
    candidates: list[dict[str, Any]] = []
    feed_errors: list[str] = []
    total_entries = 0
    matched_entries = 0

    for feed in config.get("feeds", []):
        name = feed.get("name", feed.get("url", "未命名源"))
        url = feed.get("url")
        if not url:
            continue
        try:
            entries = parse_feed(fetch_feed(url), name)
        except Exception as exc:
            message = f"{name}: {type(exc).__name__}: {exc}"
            feed_errors.append(message)
            print(f"订阅源失败：{message}", file=sys.stderr)
            continue
        total_entries += len(entries)
        for entry in entries:
            if not is_candidate(entry, config):
                continue
            published = parse_feed_datetime(entry.get("published_raw"))
            if published is None:
                continue
            if published < cutoff or published > now + timedelta(days=2):
                continue
            matched_entries += 1
            digest = item_hash(entry["title"], entry["url"])
            entry["hash"] = digest
            entry["published_at"] = published.date().isoformat()
            if digest in seen:
                continue
            candidates.append(entry)

    if feed_errors and total_entries == 0:
        print("所有订阅源均抓取失败；本次未更新状态，未创建 Issue。", file=sys.stderr)
        return 1

    candidates.sort(key=lambda item: item.get("published_at", ""), reverse=True)
    limit = int(config.get("max_candidates_per_issue", 15))
    selected = candidates[:limit]

    print(
        f"抓取 {len(config.get('feeds', []))} 个源，{total_entries} 条条目；"
        f"匹配且超出时限内 {matched_entries} 条；新线索 {len(candidates)} 条；本次发布 {len(selected)} 条"
    )
    for item in selected:
        print(f"  [{item['published_at']}] {item['title']} — {item['url']}")
    for error in feed_errors:
        print(f"  源失败：{error}", file=sys.stderr)

    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        with open(summary_path, "a", encoding="utf-8") as fh:
            fh.write("## 每日公开源监控\n\n")
            fh.write(f"- 抓取源：{len(config.get('feeds', []))} 个，条目 {total_entries} 条\n")
            fh.write(f"- 新线索：{len(candidates)} 条；本次发布：{len(selected)} 条\n")
            if feed_errors:
                fh.write("- 失败源：\n")
                for error in feed_errors:
                    fh.write(f"  - {error}\n")
            if not selected:
                fh.write("- 无新线索需要创建 Issue。\n")

    if args.dry_run:
        print("dry-run：未创建 Issue，未更新状态文件。")
        return 0
    if not selected:
        print("没有新线索，未创建 Issue，状态文件不变。")
        return 0

    token = os.environ.get("GITHUB_TOKEN", "")
    if not token:
        print("缺少 GITHUB_TOKEN，无法创建 Issue。", file=sys.stderr)
        return 2
    date_label = now.date().isoformat()
    publish_candidates(token, selected, date_label)
    for item in selected:
        seen[item["hash"]] = now.date().isoformat()

    # Prune old hashes to keep the public state file small.
    cutoff_seen = now - timedelta(days=180)
    for digest, seen_date in list(seen.items()):
        try:
            if datetime.fromisoformat(str(seen_date)).date() < cutoff_seen.date():
                del seen[digest]
        except ValueError:
            del seen[digest]
    state["version"] = 1
    state["updated_at"] = now.isoformat(timespec="seconds")
    save_state(state)
    print(f"已更新 {STATE_PATH.relative_to(ROOT)}，新增 {len(selected)} 个已见哈希。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
