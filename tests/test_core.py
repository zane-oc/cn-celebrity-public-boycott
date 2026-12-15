from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from common import (  # noqa: E402
    REQUIRED_CASE_SECTIONS,
    extract_urls,
    issue_evidence_gaps,
    item_hash,
    missing_sections,
    parse_front_matter,
    parse_issue_fields,
    privacy_findings,
    section_headings,
)


def make_nomination_body(
    sources: str = "1. https://example.org/a\n2. https://example.com/b",
    extra_field: str = "公开讨论渠道\n\n微博、豆瓣，讨论持续约两周。",
) -> str:
    fields = [
        ("人物或机构", "某演员"),
        ("类别", "个人"),
        ("争议事件", "在某公开活动中发表争议言论。"),
        ("事件发生时间", "2026-12-01"),
        ("公开来源", sources),
        ("可核实事实", "活动视频显示相关言论。"),
        ("公众主要批评", "批评其将消费与地域身份绑定。"),
        ("公众抵制表达", "部分公开账号呼吁拒绝购买其代言产品。"),
    ]
    body = []
    for label, value in fields:
        body.append(f"### {label}\n\n{value}")
    if extra_field:
        label, value = extra_field.split("\n\n", 1)
        body.append(f"### {label}\n\n{value}")
    body.append("### 提交确认\n\n- [X] 我确认内容来自公开渠道。")
    return "\n\n".join(body)


class IssueFormTests(unittest.TestCase):
    def test_parse_issue_form_fields(self) -> None:
        body = make_nomination_body()
        fields = parse_issue_fields(body)
        self.assertEqual(fields["人物或机构"], "某演员")
        self.assertIn("https://example.org/a", fields["公开来源"])
        self.assertTrue(fields["提交确认"].startswith("- [X]"))

    def test_complete_nomination_has_no_gaps(self) -> None:
        body = make_nomination_body()
        fields = parse_issue_fields(body)
        self.assertEqual(issue_evidence_gaps("nomination", fields, ["提名"]), [])

    def test_same_host_does_not_count_as_two_independent_sources(self) -> None:
        body = make_nomination_body(sources="1. https://example.org/a\n2. https://example.org/b")
        fields = parse_issue_fields(body)
        gaps = issue_evidence_gaps("nomination", fields, ["提名"])
        self.assertTrue(any("独立来源" in gap for gap in gaps))

    def test_missing_source_field_is_reported(self) -> None:
        body = make_nomination_body(sources="")
        fields = parse_issue_fields(body)
        gaps = issue_evidence_gaps("nomination", fields, ["提名"])
        self.assertTrue(any("公开来源" in gap for gap in gaps))

    def test_status_update_rejects_unknown_status(self) -> None:
        body = (
            "### 关联档案\n\npending/example.md\n\n"
            "### 建议状态\n\n网络封杀\n\n"
            "### 状态依据\n\n理由。\n\n"
            "### 公开来源\n\nhttps://example.org/a\n"
        )
        fields = parse_issue_fields(body)
        gaps = issue_evidence_gaps("status_update", fields, ["状态更新"])
        self.assertTrue(any("统一状态" in gap for gap in gaps))


class PrivacyTests(unittest.TestCase):
    def test_detects_mobile_and_id(self) -> None:
        findings = privacy_findings("联系方式 13800138000，身份证 110101199001011234。")
        self.assertIn("疑似手机号", findings)
        self.assertIn("疑似身份证号", findings)

    def test_does_not_flag_dates_or_urls(self) -> None:
        findings = privacy_findings("2026-12-15 事件，来源 https://example.org/a/20261215")
        self.assertEqual(findings, [])

    def test_detects_github_token_like_string(self) -> None:
        findings = privacy_findings("token=ghp_" + "a" * 36)
        self.assertIn("疑似 GitHub 令牌", findings)


class ArchiveDataTests(unittest.TestCase):
    def test_sections_and_front_matter(self) -> None:
        body = "\n".join(f"## {name}\n\n内容" for name in REQUIRED_CASE_SECTIONS)
        self.assertEqual(missing_sections(body), [])
        headings = section_headings(body)
        self.assertIn("可核实事实", headings)
        meta, parsed = parse_front_matter("---\nid: test-case\ntitle: 标题\n---\n\n正文")
        self.assertEqual(meta["id"], "test-case")
        self.assertEqual(parsed.strip(), "正文")

    def test_all_case_files_have_required_sections(self) -> None:
        for folder in [ROOT / "records", ROOT / "pending"]:
            for path in folder.glob("*.md"):
                if path.name.lower() == "readme.md":
                    continue
                text = path.read_text(encoding="utf-8")
                from common import split_front_matter

                _front, body = split_front_matter(text)
                self.assertEqual(missing_sections(body), [], f"{path} 缺少章节")

    def test_item_hash_ignores_utm_and_fragment(self) -> None:
        one = item_hash("标题", "https://example.org/a?utm_source=x#top")
        two = item_hash("标题", "https://example.org/a")
        self.assertEqual(one, two)

    def test_extract_urls_trims_punctuation(self) -> None:
        urls = extract_urls("见（https://example.org/a），以及 https://example.org/b。")
        self.assertEqual(urls, ["https://example.org/a", "https://example.org/b"])

    def test_repository_has_zero_records_and_one_pending(self) -> None:
        records = [p for p in (ROOT / "records").glob("*.md") if p.name.lower() != "readme.md"]
        pending = [p for p in (ROOT / "pending").glob("*.md") if p.name.lower() != "readme.md"]
        self.assertEqual(len(records), 0)
        self.assertEqual(len(pending), 1)


class MonitorTests(unittest.TestCase):
    def test_parse_feed_dates(self) -> None:
        from monitor_public import parse_feed_datetime

        a = parse_feed_datetime("Tue, 15 Dec 2026 19:05:34 +0800")
        b = parse_feed_datetime("2026-12-15 19:02:30  +0800")
        self.assertIsNotNone(a)
        self.assertIsNotNone(b)
        self.assertEqual(a.isoformat(), "2026-12-15T19:05:34+08:00")
        self.assertEqual(b.isoformat(), "2026-12-15T19:02:30+08:00")

    def test_candidate_filter(self) -> None:
        from common import load_yaml
        from monitor_public import is_candidate

        config = load_yaml(ROOT / "config" / "monitor.yml")
        self.assertTrue(
            is_candidate({"title": "网友抵制某演员新片", "summary": "争议持续"}, config)
        )
        self.assertFalse(
            is_candidate({"title": "抵制日货的网友讨论", "summary": "与娱乐无关"}, config)
        )
        self.assertFalse(
            is_candidate({"title": "某地发布电影产业政策", "summary": "没有抵制"}, config)
        )


if __name__ == "__main__":
    unittest.main()
