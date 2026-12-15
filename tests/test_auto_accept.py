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
    LIST_HEADER,
    append_row,
    make_row,
    parse_form_fields,
    parse_rows,
    review_issue,
)


def make_body(
    person: str = "测试人物",
    time_text: str = "2026-06-17",
    place: str = "北京某活动",
) -> str:
    return (
        f"### 人物\n\n{person}\n\n"
        f"### 时间\n\n{time_text}\n\n"
        f"### 地点\n\n{place}\n"
    )


class AutoAcceptTests(unittest.TestCase):
    def test_parse_three_fields(self) -> None:
        fields = parse_form_fields(make_body("甲", "2026-01-02", "上海"))
        self.assertEqual(fields["人物"], "甲")
        self.assertEqual(fields["时间"], "2026-01-02")
        self.assertEqual(fields["地点"], "上海")

    def test_valid_nomination_is_accepted(self) -> None:
        decision = review_issue(make_body(), ["提名"], 10, LIST_HEADER)
        self.assertEqual(decision["action"], "accepted")
        self.assertIn("测试人物", decision["row"])
        self.assertEqual(decision["labels_add"], [LABEL_ACCEPTED])
        self.assertTrue(decision["close"])
        updated = append_row(LIST_HEADER, decision["row"])
        self.assertEqual(len(parse_rows(updated)), 1)

    def test_missing_field_rejects(self) -> None:
        body = "### 人物\n\n只填了人物\n"
        decision = review_issue(body, ["提名"], 10, LIST_HEADER)
        self.assertEqual(decision["action"], "reject")
        self.assertEqual(decision["labels_add"], [LABEL_PENDING])
        self.assertIn("时间", decision["comment"])
        self.assertIn("地点", decision["comment"])

    def test_privacy_is_rejected_without_echoing_it(self) -> None:
        decision = review_issue(make_body(person="某人的手机 13800138000"), ["提名"], 10, LIST_HEADER)
        self.assertEqual(decision["action"], "privacy")
        self.assertEqual(decision["labels_add"], [LABEL_PRIVACY])
        self.assertNotIn("13800138000", decision["comment"])

    def test_url_is_rejected(self) -> None:
        decision = review_issue(make_body(place="https://example.org/x"), ["提名"], 10, LIST_HEADER)
        self.assertEqual(decision["action"], "reject")
        self.assertIn("网址", decision["reason"])

    def test_time_needs_a_number(self) -> None:
        decision = review_issue(make_body(time_text="很久以前"), ["提名"], 10, LIST_HEADER)
        self.assertEqual(decision["action"], "reject")
        self.assertIn("时间", decision["reason"])

    def test_duplicate_is_not_added(self) -> None:
        existing = append_row(LIST_HEADER, make_row("重复人物", "2026-01-01", "北京", 7))
        decision = review_issue(make_body("重复人物", "2026-01-01", "北京"), ["提名"], 10, existing)
        self.assertEqual(decision["action"], "duplicate")
        self.assertEqual(decision["labels_add"], [LABEL_DUPLICATE])
        self.assertTrue(decision["close"])
        self.assertIn("#7", decision["comment"])
        self.assertIn("自动关闭", decision["comment"])

    def test_same_issue_already_listed_is_closed(self) -> None:
        existing = append_row(LIST_HEADER, make_row("同一 Issue", "2026-01-01", "北京", 10))
        decision = review_issue(make_body("同一 Issue", "2026-01-01", "北京"), ["提名"], 10, existing)
        self.assertEqual(decision["action"], "accepted_existing")
        self.assertTrue(decision["close"])

    def test_already_accepted_label_is_skipped(self) -> None:
        decision = review_issue(make_body(), ["提名", LABEL_ACCEPTED], 10, LIST_HEADER)
        self.assertEqual(decision["action"], "skip")

    def test_pipe_is_escaped_in_row(self) -> None:
        decision = review_issue(make_body(place="北京|上海"), ["提名"], 10, LIST_HEADER)
        self.assertEqual(decision["action"], "accepted")
        self.assertIn("北京｜上海", decision["row"])
        self.assertEqual(len(parse_rows(append_row(LIST_HEADER, decision["row"]))), 1)


if __name__ == "__main__":
    unittest.main()
