import os
import sys
import unittest

_CAL = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "scripts", "calendar_events"))
sys.path.insert(0, _CAL)

from importance import classify_importance, cross_check_importance  # noqa: E402


class TestImportance(unittest.TestCase):
    def test_high_keywords(self):
        self.assertEqual(classify_importance("US Nonfarm Payrolls"), "high")
        self.assertEqual(classify_importance("한국은행 금융통화위원회 기준금리 결정"), "high")
        self.assertEqual(classify_importance("Consumer Price Index (CPI) m/m"), "high")

    def test_medium_keywords(self):
        self.assertEqual(classify_importance("US Retail Sales m/m"), "medium")
        self.assertEqual(classify_importance("Manufacturing PMI"), "medium")

    def test_low_default(self):
        self.assertEqual(classify_importance("Some minor regional survey"), "low")

    def test_unknown_for_empty_title(self):
        self.assertEqual(classify_importance(""), "unknown")
        self.assertEqual(classify_importance(None), "unknown")

    def test_cross_check_flags_mismatch(self):
        warning = cross_check_importance("FOMC Rate Decision", "low")
        self.assertIsNotNone(warning)
        self.assertIn("rule=high", warning)

    def test_cross_check_no_warning_when_matching(self):
        self.assertIsNone(cross_check_importance("FOMC Rate Decision", "high"))

    def test_cross_check_none_when_source_unknown(self):
        self.assertIsNone(cross_check_importance("FOMC Rate Decision", "unknown"))
        self.assertIsNone(cross_check_importance("FOMC Rate Decision", None))

    def test_domestic_high_keywords(self):
        for title in (
            "2026년 9월 금융통화위원회 기준금리 결정",
            "금통위 통화정책방향 결정회의",
            "2026년 3/4분기 실질 국내총생산(속보)",
            "2026년 3/4분기 국민소득(잠정)",
            "2026년 8월 소비자물가지수",
            "2026년 11월 소비자물가동향",
            "2026년 11월 수출입동향",
            "수출입 동향",
            "Korea Exports and Imports (Monthly)",
            "2026년 10월 국제수지(잠정)",
            "2026년 10월 경상수지",
        ):
            with self.subTest(title=title):
                self.assertEqual(classify_importance(title), "high")

    def test_domestic_medium_keywords(self):
        for title in (
            "2026년 11월 고용동향",
            "2026년 11월 생산자물가지수(잠정)",
            "2026년 3/4분기 가계신용(잠정)",
            "2026년 11월 산업활동동향",
        ):
            with self.subTest(title=title):
                self.assertEqual(classify_importance(title), "medium")

    def test_unlisted_bok_indicators_stay_low(self):
        for title in (
            "2026년 10월 통화 및 유동성",
            "2026년 11월 수출입물가지수 및 무역지수(잠정)",
            "2026년 3/4분기 기업경영분석",
            "2026년 12월 소비자동향조사 결과",
            "2026년 11월 금융기관 가중평균금리",
            "2026년 12월 기업경기조사 결과 및 경제심리지수(ESI)",
            "2026년 3/4분기 차주별 가계부채",
            "2024년 산업연관표",
            "2026년 3/4분기 예금취급기관 산업별대출금",
            "2026년 3/4분기 국제투자대조표",
        ):
            with self.subTest(title=title):
                self.assertEqual(classify_importance(title), "low")

    def test_disclosure_never_promoted_even_with_macro_keywords(self):
        for title in (
            "에이치디씨자산운용 - [기재정정]일괄신고서(HDCPIMCO미국하이일드증권투자신탁)",
            "신한자산운용 - [기재정정]일괄신고서(신한BEST장기주택마련증권자투자신탁)",
            "OO은행 - 기준금리 연동 채권 발행 결정",
            "OO공사 - 국민소득 및 생산자물가 관련 공시",
        ):
            with self.subTest(title=title):
                self.assertEqual(classify_importance(title, category="disclosure"), "low")
        self.assertEqual(classify_importance("", category="disclosure"), "unknown")
        self.assertIsNone(cross_check_importance("HDCPIMCO 펀드 공시", "low", category="disclosure"))


if __name__ == "__main__":
    unittest.main()
