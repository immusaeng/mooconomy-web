"""T-SITE-FIX 6-1 web PR 회귀 테스트 (점검표 1·2 웹 생성기, 4·5·6·7)."""
import os
import re
import sys
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "scripts", "archive_export"))

import build_issue_page as bip  # noqa: E402
import build_weekly_page as bwp  # noqa: E402


def _read(rel):
    with open(os.path.join(ROOT, rel), encoding="utf-8") as f:
        return f.read()


def _contrast_ratio(fg_hex, bg_hex):
    def lum(h):
        h = h.lstrip("#")
        rgb = [int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4)]
        lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]
        return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]
    l1, l2 = sorted([lum(fg_hex), lum(bg_hex)], reverse=True)
    return (l1 + 0.05) / (l2 + 0.05)


class SiteFix61Tests(unittest.TestCase):
    def test_item1_subscribe_url_points_to_subscribe_anchor(self):
        self.assertEqual(bip._SUBSCRIBE_URL, "/#subscribe")
        meta = {
            "public_path": "/weekly/2026-W52.html",
            "title": "Mooconomy WEEKLY 2026-W52 리캡",
            "morning_thesis": "요약",
            "published_at": None,
            "published_at_is_approximate": True,
            "prev_path": None, "prev_week_id": None,
            "next_path": None, "next_week_id": None,
        }
        weekly_html = bwp.render_weekly_page(
            "<!DOCTYPE html><html><head><title>T</title><style>body{}</style></head>\n<body><p>ok</p></body></html>",
            meta,
        )
        self.assertIn('href="/#subscribe"', weekly_html)
        self.assertNotIn("/#home/subscribe", weekly_html)

    def test_item2_mooten_mobile_responsive_css_present(self):
        self.assertIn('td[width="289"]', bip._WEB_RESPONSIVE_OVERRIDE_CSS)
        self.assertIn('padding:0 48px', bip._WEB_RESPONSIVE_OVERRIDE_CSS)

    def test_item5_contrast_tokens_and_subpage_footer_unified(self):
        css = _read("styles.css")
        m_meta = re.search(r"--meta:\s*(#[0-9A-Fa-f]{6})", css)
        self.assertIsNotNone(m_meta)
        meta_hex = m_meta.group(1)
        for bg in ("#EFEAD9", "#FBF7ED", "#F7F1DF", "#F2E4C0"):
            self.assertGreaterEqual(_contrast_ratio(meta_hex, bg), 4.5, f"--meta {meta_hex} on {bg}")
        self.assertRegex(css, r"\.site-foot,\s*\.foot\s*\{[^}]*background:\s*var\(--ink\)")
        self.assertRegex(css, r"\.foot-cols h4,\s*\.foot-cols h5\s*\{")
        self.assertRegex(css, r"\.foot-wordmark,\s*\.foot \.wordmark-sm\s*\{")
        m_bot = re.search(r"\.foot-bot\s*\{[^}]*color:\s*var\((--[a-z-]+)\)", css)
        self.assertIsNotNone(m_bot)
        self.assertNotEqual(m_bot.group(1), "--meta")

    def test_item6_subscribe_input_label_and_focus_visible(self):
        html = _read("index.html")
        css = _read("styles.css")
        self.assertIn('<label for="subEmail" class="sr-only">', html)
        self.assertIn('<input id="subEmail" type="email"', html)
        self.assertIn(".sr-only {", css)
        self.assertIn(".sub-form input[type=email]:focus-visible", css)
        self.assertNotIn(".sub-form input[type=email]:focus { outline: none;", css)

    def test_item7_clean_description_fallback_when_thesis_equals_title(self):
        meta = {
            "issue_date": "2026-12-24",
            "public_path": "/issues/2026-12-24.html",
            "title": "동일한 제목",
            "morning_thesis": "동일한 제목",
        }
        email_html = (
            '<!DOCTYPE html><html><head><title>Daily MOO:conomy</title><style>body{}</style></head>\n'
            '<body><h1 class="hero-headline">동일한 제목</h1>'
            '<div class="deck-line">— 부제 요약 문장입니다.</div>'
            '<table class="signals"><tr><td class="idx-num">01</td><td class="t">첫 번째 핵심 시그널입니다.</td></tr></table>'
            '<table class="brand-wrap"><tr><td>VIEW</td></tr></table></body></html>'
        )
        rendered = bip.render_from_public_safe_email(email_html, meta)
        self.assertIn('<meta name="description" content="부제 요약 문장입니다. 첫 번째 핵심 시그널입니다.">', rendered)
        self.assertIn('<meta property="og:description" content="부제 요약 문장입니다. 첫 번째 핵심 시그널입니다.">', rendered)

        # Fallback even without body summary
        desc_only = bip._clean_description(meta)
        self.assertTrue(desc_only)
        self.assertIn("2026-12-24", desc_only)

        # JSON record fallback
        rec = {
            "preheader": "레코드 프리헤더",
            "thesis": {"three_signals": ["시그널 1"]},
            "main_story": {}, "narratives": {}, "sources": [], "metrics": [],
        }
        rendered_json = bip.render_from_json_record(rec, meta)
        self.assertIn('<meta name="description" content="레코드 프리헤더 시그널 1">', rendered_json)

    def test_item7_static_pages_have_og_image_and_privacy_description(self):
        for path in ("weekly.html", "markets.html", "privacy.html"):
            html = _read(path)
            self.assertIn('property="og:image"', html, path)
            self.assertIn('name="twitter:image"', html, path)
            self.assertIn('name="description"', html, path)

    def test_m5_option_b_markets_noindex_kept_and_excluded_from_sitemap(self):
        import build_sitemap as bsm
        html = _read("markets.html")
        self.assertIn('name="robots" content="noindex,nofollow"', html)
        self.assertNotIn("https://mooconomy.co.kr/markets.html", [loc for loc, _, _ in bsm.STATIC_PAGES])
        self.assertNotIn("markets.html", bsm.build_sitemap([]))


if __name__ == "__main__":
    unittest.main()
