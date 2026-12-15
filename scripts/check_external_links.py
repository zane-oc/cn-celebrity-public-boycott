#!/usr/bin/env python3
"""Check whether public source URLs listed in case files are reachable.

Only 404/410 are treated as broken. 401/403/429 may be anti-bot responses;
timeouts and 5xx are reported as unconfirmed rather than broken.
"""

from __future__ import annotations

import argparse
import os
import sys
import urllib.error
import urllib.request
from typing import Any

from common import (
    ROOT,
    add_labels,
    api_request,
    default_repo,
    iter_cases,
    now_bjt,
    repo_path,
    search_issues,
)

USER_AGENT = "Mozilla/5.0 (compatible; dsh-go-public-archive-link-check/1.0)"
TITLE = "[链接核查] 来源链接需复核"


def check_url(url: str, timeout: int = 15) -> tuple[str, str]:
    request = urllib.request.Request(
        url,
        headers={"User-Agent": USER_AGENT, "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return "reachable", f"HTTP {response.status}"
    except urllib.error.HTTPError as exc:
        if exc.code in {404, 410}:
            return "broken", f"HTTP {exc.code}"
        if exc.code in {401, 403, 429}:
            return "blocked", f"HTTP {exc.code}（可能是反爬限制）"
        return "unknown", f"HTTP {exc.code}"
    except Exception as exc:
        return "unknown", f"{type(exc).__name__}: {exc}"


def collect_sources() -> list[dict[str, str]]:
    found: dict[str, dict[str, str]] = {}
    for case in iter_cases():
        meta = case["meta"]
        if not meta:
            continue
        for source in meta.get("sources") or []:
            url = str(source.get("url", "")).strip()
            if not url:
                continue
            if url not in found:
                found[url] = {
                    "case": str(meta.get("title", case["path"].stem)),
                    "file": case["path"].relative_to(ROOT).as_posix(),
                    "id": str(source.get("id", "")),
                    "url": url,
                }
    return list(found.values())


def render_results(results: list[dict[str, Any]]) -> str:
    broken = [item for item in results if item["status"] == "broken"]
    blocked = [item for item in results if item["status"] == "blocked"]
    unknown = [item for item in results if item["status"] == "unknown"]
    lines = [
        f"- 检查时间：{now_bjt().isoformat(timespec='seconds')}（Asia/Shanghai）",
        f"- 检查 URL：{len(results)} 个；404/410：{len(broken)} 个；被反爬拦截：{len(blocked)} 个；无法确认：{len(unknown)} 个。",
        "",
        "> 只有 404/410 被标记为失效。401/403/429 可能只是自动访问被拦截，5xx/超时属于暂时无法确认，均不能据此断定来源内容无效。",
        "",
        "## 失效链接（404/410）",
        "",
    ]
    if broken:
        lines.extend(
            [
                "| 档案 | 来源 | 链接 | 结果 |",
                "|---|---|---|---|",
            ]
        )
        for item in broken:
            lines.append(
                f"| {item['case']} | {item['id']} | [打开]({item['url']}) | {item['detail']} |"
            )
    else:
        lines.append("本次未发现 404/410。")
    lines.append("")
    if blocked:
        lines.extend(["## 访问受限制（需人工确认）", ""])
        for item in blocked[:30]:
            lines.append(f"- {item['case']} / {item['id']}：[{item['url']}]({item['url']}) — {item['detail']}")
        lines.append("")
    if unknown:
        lines.extend(["## 暂时无法确认（需人工复核）", ""])
        for item in unknown[:30]:
            lines.append(f"- {item['case']} / {item['id']}：[{item['url']}]({item['url']}) — {item['detail']}")
        lines.append("")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--no-publish", action="store_true", help="只打印，不创建/关闭 Issue")
    args = parser.parse_args()
    sources = collect_sources()
    results: list[dict[str, Any]] = []
    for source in sources:
        status, detail = check_url(source["url"])
        item = {**source, "status": status, "detail": detail}
        results.append(item)
        print(f"{status:9s} {source['file']} [{source['id']}] {source['url']} — {detail}")

    broken = [item for item in results if item["status"] == "broken"]
    reachable = [item for item in results if item["status"] in {"reachable", "blocked"}]
    print(f"结果：共 {len(results)} 个 URL，404/410 {len(broken)} 个。")
    if results and not reachable:
        print("所有 URL 均被限制或无法确认，不能据此判断链接有效性。", file=sys.stderr)
        return 1

    if args.no_publish:
        print(render_results(results))
        return 0
    token = os.environ.get("GITHUB_TOKEN", "")
    if not token:
        print("未设置 GITHUB_TOKEN：只输出结果，未创建/更新 Issue。")
        print(render_results(results))
        return 0
    repo = default_repo()
    try:
        existing = search_issues(
            token,
            f'repo:{repo} is:issue is:open in:title "{TITLE}"',
            per_page=5,
        )
    except Exception as exc:
        print(f"查找链接核查 Issue 失败：{exc}", file=sys.stderr)
        existing = []
    issue = next((item for item in existing if item.get("title") == TITLE), None)
    body = "# 来源链接有效性核查\n\n" + render_results(results)

    if broken:
        if issue:
            api_request(
                "PATCH",
                repo_path(f"/issues/{issue['number']}"),
                token,
                payload={"body": body},
            )
            add_labels(token, int(issue["number"]), ["链接待核查"])
            print(f"已更新链接核查 Issue #{issue['number']}")
        else:
            created = api_request(
                "POST",
                repo_path("/issues"),
                token,
                payload={"title": TITLE, "body": body, "labels": ["链接待核查"]},
            )
            print(f"已创建链接核查 Issue #{created['number']}")
    elif issue:
        api_request(
            "POST",
            repo_path(f"/issues/{issue['number']}/comments"),
            token,
            payload={"body": "本次自动复查未发现 404/410；如有访问受限或无法确认项，请人工复核。\n\n" + render_results(results)},
        )
        api_request(
            "PATCH",
            repo_path(f"/issues/{issue['number']}"),
            token,
            payload={"state": "closed"},
        )
        print(f"本次未发现失效链接，已关闭链接核查 Issue #{issue['number']}")
    else:
        print("本次未发现失效链接，且没有既有 Issue 需要关闭。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
