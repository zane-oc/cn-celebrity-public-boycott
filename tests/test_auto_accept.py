from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from auto_accept import (  # noqa: E402
    LABEL_ACCEPTED,
    LABEL_DUPLICATE,
    LABEL_PENDING,
    LABEL_PRIVACY,
    append_row,
    make_row,
    parse_form_fields,
    parse_rows,
    review_issue,
)

README_TEMPLATE = """# 测试

<!-- LIST:START -->
| 时间 | 地点 | 人物 | 干了什么 |
|---|---|---|---|
<!-- LIST:END -->

## 其他
"""


def make_body(
    time_text: str = "2026-06-17",
    place: str = "北京某活动",
    person: str = "测试人物",
    action: str = "公开发言引发争议",
) -> str:
    return (
        f"### 时间\n\n{time_text}\n\n"
        f"### 地点\n\n{place}\n\n"
        f"### 人物\n\n{person}\n\n"
        f"### 干了什么\n\n{action}\n"
    )


class AutoAcceptTests(unittest.TestCase):
    def test_parse_four_fields(self) -> None:
        fields = parse_form_fields(make_body("2026-01-02", "上海", "甲", "做了某件事"))
        self.assertEqual(fields["时间"], "2026-01-02")
        self.assertEqual(fields["地点"], "上海")
        self.assertEqual(fields["人物"], "甲")
        self.assertEqual(fields["干了什么"], "做了某件事")

    def test_valid_nomination_is_added_to_readme(self) -> None:
        decision = review_issue(make_body(), ["提名"], 10, README_TEMPLATE)
        self.assertEqual(decision["action"], "accepted")
        self.assertIn("测试人物", decision["row"])
        self.assertEqual(decision["labels_add"], [LABEL_ACCEPTED])
        self.assertTrue(decision["close"])
        updated = append_row(README_TEMPLATE, decision["row"])
        rows = parse_rows(updated)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["人物"], "测试人物")
        self.assertEqual(rows[0]["干了什么"], "公开发言引发争议")
        self.assertEqual(rows[0]["issue"], 10)
        self.assertIn("# 测试", updated)
        self.assertIn("## 其他", updated)

    def test_missing_field_rejects(self) -> None:
        body = "### 时间\n\n2026-01-01\n\n### 人物\n\n只有两项\n"
        decision = review_issue(body, ["提名"], 10, README_TEMPLATE)
        self.assertEqual(decision["action"], "reject")
        self.assertEqual(decision["labels_add"], [LABEL_PENDING])
        self.assertIn("地点", decision["comment"])
        self.assertIn("干了什么", decision["comment"])

    def test_privacy_is_rejected_without_echoing_it(self) -> None:
        decision = review_issue(
            make_body(person="某人的手机 13800138000"),
            ["提名"],
            10,
            README_TEMPLATE,
        )
        self.assertEqual(decision["action"], "privacy")
        self.assertEqual(decision["labels_add"], [LABEL_PRIVACY])
        self.assertNotIn("13800138000", decision["comment"])

    def test_url_is_rejected(self) -> None:
        decision = review_issue(
            make_body(action="详见 https://example.org/x"),
            ["提名"],
            10,
            README_TEMPLATE,
        )
        self.assertEqual(decision["action"], "reject")
        self.assertIn("网址", decision["reason"])

    def test_time_needs_a_number(self) -> None:
        decision = review_issue(make_body(time_text="很久以前"), ["提名"], 10, README_TEMPLATE)
        self.assertEqual(decision["action"], "reject")
        self.assertIn("时间", decision["reason"])

    def test_duplicate_is_not_added_and_is_closed(self) -> None:
        existing = append_row(
            README_TEMPLATE,
            make_row("2026-01-01", "北京", "重复人物", "某行为", 7),
        )
        decision = review_issue(
            make_body("2026-01-01", "北京", "重复人物", "某行为"),
            ["提名"],
            10,
            existing,
        )
        self.assertEqual(decision["action"], "duplicate")
        self.assertEqual(decision["labels_add"], [LABEL_DUPLICATE])
        self.assertTrue(decision["close"])
        self.assertIn("#7", decision["comment"])
        self.assertIn("自动关闭", decision["comment"])

    def test_same_issue_already_listed_is_closed(self) -> None:
        existing = append_row(
            README_TEMPLATE,
            make_row("2026-01-01", "北京", "同一 Issue", "某行为", 10),
        )
        decision = review_issue(
            make_body("2026-01-01", "北京", "同一 Issue", "某行为"),
            ["提名"],
            10,
            existing,
        )
        self.assertEqual(decision["action"], "accepted_existing")
        self.assertTrue(decision["close"])

    def test_already_accepted_label_is_skipped(self) -> None:
        decision = review_issue(make_body(), ["提名", LABEL_ACCEPTED], 10, README_TEMPLATE)
        self.assertEqual(decision["action"], "skip")

    def test_pipe_is_escaped_in_row(self) -> None:
        decision = review_issue(
            make_body(place="北京|上海", action="发言|引发讨论"),
            ["提名"],
            10,
            README_TEMPLATE,
        )
        self.assertEqual(decision["action"], "accepted")
        self.assertIn("北京｜上海", decision["row"])
        self.assertIn("发言｜引发讨论", decision["row"])
        self.assertEqual(len(parse_rows(append_row(README_TEMPLATE, decision["row"]))), 1)


if __name__ == "__main__":
    unittest.main()
