from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from auto_accept import (  # noqa: E402
    LABEL_ACCEPTED,
    LABEL_DUPLICATE,
    LABEL_MANUAL_REVIEW,
    LABEL_PENDING,
    LABEL_PRIVACY,
    append_row,
    make_row,
    matches_result,
    parse_form_fields,
    parse_rows,
    review_issue,
    search_tavily,
)

README_TEMPLATE = """# 测试

<!-- LIST:START -->
| 时间 | 地点 | 人物 | 干了什么 |
|---|---|---|---|
<!-- LIST:END -->

## 其他
"""


class FakeResponse:
    def __init__(self, payload: dict) -> None:
        self.payload = payload

    def read(self) -> bytes:
        import json

        return json.dumps(self.payload).encode("utf-8")

    def __enter__(self) -> "FakeResponse":
        return self

    def __exit__(self, *_args: object) -> None:
        return None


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


def verified(values: dict[str, str]) -> dict:
    return {
        "ok": True,
        "sources": [
            {"title": "测试报道", "url": "https://example.org/news"},
        ],
        "reason": "搜索到相符的公开结果",
    }


def no_match(values: dict[str, str]) -> dict:
    return {"ok": False, "sources": [], "reason": "没有找到与四项内容相符的搜索结果"}


def search_error(values: dict[str, str]) -> dict:
    return {"ok": False, "sources": [], "error": "Tavily HTTP 429"}


class AutoAcceptTests(unittest.TestCase):
    def test_parse_four_fields(self) -> None:
        fields = parse_form_fields(make_body("2026-01-02", "上海", "甲", "做了某件事"))
        self.assertEqual(fields["时间"], "2026-01-02")
        self.assertEqual(fields["地点"], "上海")
        self.assertEqual(fields["人物"], "甲")
        self.assertEqual(fields["干了什么"], "做了某件事")

    def test_valid_nomination_is_added_to_readme(self) -> None:
        decision = review_issue(make_body(), ["提名"], 10, README_TEMPLATE, verified)
        self.assertEqual(decision["action"], "accepted")
        self.assertIn("测试人物", decision["row"])
        self.assertEqual(decision["labels_add"], [LABEL_ACCEPTED])
        self.assertTrue(decision["close"])
        self.assertIn("搜索依据", decision["comment"])
        self.assertIn("https://example.org/news", decision["comment"])
        updated = append_row(README_TEMPLATE, decision["row"])
        rows = parse_rows(updated)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["人物"], "测试人物")
        self.assertEqual(rows[0]["干了什么"], "公开发言引发争议")
        self.assertEqual(rows[0]["issue"], 10)
        self.assertIn("# 测试", updated)
        self.assertIn("## 其他", updated)

    def test_missing_field_rejects_without_searching(self) -> None:
        called = []

        def verifier(values: dict[str, str]) -> dict:
            called.append(values)
            return {"ok": True, "sources": []}

        body = "### 时间\n\n2026-01-01\n\n### 人物\n\n只有两项\n"
        decision = review_issue(body, ["提名"], 10, README_TEMPLATE, verifier)
        self.assertEqual(decision["action"], "reject")
        self.assertEqual(decision["labels_add"], [LABEL_PENDING])
        self.assertIn("地点", decision["comment"])
        self.assertIn("干了什么", decision["comment"])
        self.assertEqual(called, [])

    def test_search_no_match_goes_to_manual_review(self) -> None:
        decision = review_issue(make_body(), ["提名"], 10, README_TEMPLATE, no_match)
        self.assertEqual(decision["action"], "manual_review")
        self.assertEqual(decision["labels_add"], [LABEL_MANUAL_REVIEW])
        self.assertEqual(decision["assignees"], ["zane-oc"])
        self.assertFalse(decision["close"])
        self.assertIn("没有搜索到", decision["comment"])
        self.assertIn("人工审核", decision["comment"])

    def test_search_error_goes_to_manual_review(self) -> None:
        decision = review_issue(make_body(), ["提名"], 10, README_TEMPLATE, search_error)
        self.assertEqual(decision["action"], "manual_review")
        self.assertEqual(decision["labels_add"], [LABEL_MANUAL_REVIEW])
        self.assertEqual(decision["assignees"], ["zane-oc"])
        self.assertFalse(decision["close"])
        self.assertIn("自动搜索暂时不可用", decision["comment"])
        self.assertIn("人工审核", decision["comment"])

    def test_result_matching_requires_person_location_and_action(self) -> None:
        values = {
            "时间": "2026-06-17",
            "地点": "北京首映礼",
            "人物": "韩红",
            "干了什么": "在首映礼上呼吁观众支持票房",
        }
        relevant = {
            "title": "韩红在北京首映礼上呼吁观众支持票房",
            "content": "6月17日，韩红在北京首映礼上发言，呼吁观众支持票房。",
        }
        same_person_only = {
            "title": "韩红参加公益活动",
            "content": "韩红近日参加公益活动。",
        }
        missing_person = {
            "title": "北京首映礼呼吁观众支持票房",
            "content": "6月17日首映礼上呼吁观众支持票房。",
        }
        self.assertTrue(matches_result(values, relevant))
        self.assertFalse(matches_result(values, same_person_only))
        self.assertFalse(matches_result(values, missing_person))

    def test_tavily_request_uses_key_and_parses_matches(self) -> None:
        values = {
            "时间": "2026-06-17",
            "地点": "北京首映礼",
            "人物": "韩红",
            "干了什么": "在首映礼上呼吁观众支持票房",
        }
        captured = {}

        def fake_urlopen(request, timeout):
            captured["url"] = request.full_url
            captured["auth"] = request.get_header("Authorization")
            captured["keyless"] = request.get_header("X-Tavily-Access-Mode")
            return FakeResponse(
                {
                    "results": [
                        {
                            "title": "韩红在北京首映礼上呼吁观众支持票房",
                            "content": "6月17日，韩红在北京首映礼上发言。",
                            "url": "https://example.org/news",
                            "score": 0.88,
                        }
                    ]
                }
            )

        with patch.dict("os.environ", {"TAVILY_API_KEY": "tvly-test"}, clear=False):
            with patch("auto_accept.urllib.request.urlopen", side_effect=fake_urlopen):
                result = search_tavily(values)

        self.assertTrue(result["ok"])
        self.assertEqual(result["sources"][0]["url"], "https://example.org/news")
        self.assertEqual(captured["url"], "https://api.tavily.com/search")
        self.assertEqual(captured["auth"], "Bearer tvly-test")
        self.assertIsNone(captured["keyless"])

    def test_tavily_without_key_uses_keyless_mode(self) -> None:
        values = {
            "时间": "2026-06-17",
            "地点": "北京首映礼",
            "人物": "韩红",
            "干了什么": "在首映礼上呼吁观众支持票房",
        }
        captured = {}

        def fake_urlopen(request, timeout):
            captured["keyless"] = request.headers.get("X-tavily-access-mode")
            return FakeResponse({"results": []})

        with patch.dict("os.environ", {"TAVILY_API_KEY": ""}, clear=False):
            with patch("auto_accept.urllib.request.urlopen", side_effect=fake_urlopen):
                result = search_tavily(values)

        self.assertFalse(result["ok"])
        self.assertEqual(captured["keyless"], "keyless")

    def test_privacy_is_rejected_without_echoing_it(self) -> None:
        decision = review_issue(
            make_body(person="某人的手机 13800138000"),
            ["提名"],
            10,
            README_TEMPLATE,
            verified,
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
            verified,
        )
        self.assertEqual(decision["action"], "reject")
        self.assertIn("网址", decision["reason"])

    def test_time_needs_a_number(self) -> None:
        decision = review_issue(
            make_body(time_text="很久以前"),
            ["提名"],
            10,
            README_TEMPLATE,
            verified,
        )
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
            verified,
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
            verified,
        )
        self.assertEqual(decision["action"], "accepted_existing")
        self.assertTrue(decision["close"])

    def test_already_accepted_label_is_skipped(self) -> None:
        decision = review_issue(
            make_body(),
            ["提名", LABEL_ACCEPTED],
            10,
            README_TEMPLATE,
            verified,
        )
        self.assertEqual(decision["action"], "skip")

    def test_pipe_is_escaped_in_row(self) -> None:
        decision = review_issue(
            make_body(place="北京|上海", action="发言|引发讨论"),
            ["提名"],
            10,
            README_TEMPLATE,
            verified,
        )
        self.assertEqual(decision["action"], "accepted")
        self.assertIn("北京｜上海", decision["row"])
        self.assertIn("发言｜引发讨论", decision["row"])
        self.assertEqual(len(parse_rows(append_row(README_TEMPLATE, decision["row"]))), 1)


if __name__ == "__main__":
    unittest.main()
