#!/usr/bin/env python3
"""Create or update repository labels to match config/labels.yml."""

from __future__ import annotations

import os
import sys
from typing import Any

from common import (
    api_request,
    default_repo,
    label_config,
)


def main() -> int:
    token = os.environ.get("GITHUB_TOKEN", "")
    if not token:
        print("缺少 GITHUB_TOKEN", file=sys.stderr)
        return 2
    repo = default_repo()
    existing: dict[str, dict[str, Any]] = {}
    page = 1
    while True:
        batch = api_request(
            "GET",
            f"/repos/{repo}/labels",
            token,
            params={"per_page": 100, "page": page},
        ) or []
        for item in batch:
            existing[item["name"].casefold()] = item
        if len(batch) < 100:
            break
        page += 1
    changed = 0
    for label in label_config():
        name = label["name"]
        current = existing.get(name.casefold())
        if current is None:
            api_request(
                "POST",
                f"/repos/{repo}/labels",
                token,
                payload={
                    "name": name,
                    "color": label["color"],
                    "description": label["description"],
                },
            )
            print(f"创建标签：{name}")
            changed += 1
        elif (
            current.get("color", "").lower() != label["color"].lower()
            or current.get("description") != label["description"]
        ):
            api_request(
                "PATCH",
                f"/repos/{repo}/labels/{current['name']}",
                token,
                payload={
                    "new_name": name,
                    "color": label["color"],
                    "description": label["description"],
                },
            )
            print(f"更新标签：{name}")
            changed += 1
    print(f"完成，共变更 {changed} 个标签。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
