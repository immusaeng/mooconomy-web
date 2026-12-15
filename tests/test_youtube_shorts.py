"""MOO:TUBE (YouTube Shorts) 워크플로·파서·홈 섹션·아카이브 ▶ 링크 회귀 테스트."""
from __future__ import annotations

import contextlib
import datetime as dt
import functools
import http.server
import json
import os
import re
import shutil
import socket
import sys
import tempfile
import threading
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "youtube"))
sys.path.insert(0, str(ROOT / "scripts" / "home_prerender"))

import update_youtube as uy  # noqa: E402
import update_home_static as uhs  # noqa: E402


SAMPLE_UUSH_XML = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns:yt="http://www.youtube.com/xml/schemas/2015" xmlns:media="http://search.yahoo.com/mrss/" xmlns="http://www.w3.org/2005/Atom">
 <yt:playlistId>UUSHPq0u3k3-RVftkwA-UaE-Aw</yt:playlistId>
 <yt:channelId>UCPq0u3k3-RVftkwA-UaE-Aw</yt:channelId>
 <title>Short videos</title>
 <entry>
  <id>yt:video:ZnC57dPjf9U</id>
  <yt:videoId>ZnC57dPjf9U</yt:videoId>
  <title>237조 원 빠져나갔다, 외국인 사상 최대 이탈 #Shorts</title>
  <link rel="alternate" href="https://www.youtube.com/shorts/ZnC57dPjf9U"/>
  <published>2026-12-13T10:05:35+00:00</published>
 </entry>
 <entry>
  <id>yt:video:-iJDMI6fr8g</id>
  <yt:videoId>-iJDMI6fr8g</yt:videoId>
  <title>한국 AI 비서 전쟁, 이제 진짜 시작입니다 #Shorts</title>
  <link rel="alternate" href="https://www.youtube.com/shorts/-iJDMI6fr8g"/>
  <published>2026-12-13T10:04:01+00:00</published>
 </entry>
</feed>
"""

SAMPLE_STRUCTURED_XML = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns:yt="http://www.youtube.com/xml/schemas/2015" xmlns="http://www.w3.org/2005/Atom">
 <entry>
  <yt:videoId>SumVid12345</yt:videoId>
  <title>[요약] 코스피 반등 핵심 3가지 #Shorts</title>
  <link rel="alternate" href="https://www.youtube.com/shorts/SumVid12345"/>
  <published>2026-12-13T16:30:00+00:00</published>
 </entry>
 <entry>
  <yt:videoId>AiVid678901</yt:videoId>
  <title>[AI] 오픈소스 모델 경쟁 가속 #Shorts</title>
  <link rel="alternate" href="https://www.youtube.com/shorts/AiVid678901"/>
  <published>2026-12-13T16:40:00+00:00</published>
 </entry>
 <entry>
  <yt:videoId>MiscVid9999</yt:videoId>
  <title>채널 소개 영상 #Shorts</title>
  <link rel="alternate" href="https://www.youtube.com/shorts/MiscVid9999"/>
  <published>2026-12-13T16:10:00+00:00</published>
 </entry>
</feed>
"""

EMPTY_XML = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns:yt="http://www.youtube.com/xml/schemas/2015" xmlns="http://www.w3.org/2005/Atom">
 <title>Short videos</title>
</feed>
"""

# 1x1 dark PNG for offline-safe thumbnail interception in Playwright tests.
TINY_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc`\x00\x00\x00\x02\x00\x01"
    b"\xe2!\xbc3\x00\x00\x00\x00IEND\xaeB`\x82"
)


def _free_port() -> int:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


@contextlib.contextmanager
def _served_site_copy(mutate=None):
    tmp_root = tempfile.mkdtemp(prefix="mooconomy_tube_test_")
    httpd = None
    try:
        shutil.copytree(
            ROOT,
            tmp_root,
            dirs_exist_ok=True,
            ignore=shutil.ignore_patterns(".git", "__pycache__", "_build_tmp*", ".pytest_cache"),
        )
        if mutate:
            mutate(Path(tmp_root))
        port = _free_port()
        handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=tmp_root)
        httpd = http.server.ThreadingHTTPServer(("127.0.0.1", port), handler)
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        yield f"http://127.0.0.1:{port}", Path(tmp_root)
    finally:
        if httpd:
            httpd.shutdown()
            httpd.server_close()
        shutil.rmtree(tmp_root, ignore_errors=True)


class WorkflowAndStaticContractTests(unittest.TestCase):
    def test_workflow_is_dispatch_only_no_secrets_has_concurrency_and_rebase_retry(self):
        wf = (ROOT / ".github" / "workflows" / "update-youtube.yml").read_text(encoding="utf-8")
        self.assertIn("workflow_dispatch:", wf)
        self.assertNotIn("schedule:", wf)
        self.assertNotIn("cron:", wf)
        self.assertIn("contents: write", wf)
        self.assertNotIn("secrets.", wf)
        self.assertIn("concurrency:", wf)
        self.assertIn("cancel-in-progress: false", wf)
        self.assertIn("git rebase origin/main", wf)
        self.assertIn("03-dataflow.md", wf)

    def test_index_html_section_placement_no_static_iframe_and_prerender_safe(self):
        html = (ROOT / "index.html").read_text(encoding="utf-8")
        self.assertNotIn("<iframe", html.lower())
        self.assertNotIn('<section class="tube"', html)
        self.assertNotIn('id="moocheckCard"', html)
        aside_start = html.index('<aside class="cover-aside">')
        aside_end = html.index("</aside>", aside_start)
        metrics_pos = html.index('class="ac-card ac-metrics"', aside_start, aside_end)
        tube_pos = html.index('class="ac-card ac-tube" id="tube"', aside_start, aside_end)
        self.assertLess(metrics_pos, tube_pos)
        self.assertIn("https://www.youtube.com/@mooconomy/shorts", html[tube_pos:aside_end])
        self.assertIn("쇼츠 전체 보기 →", html[tube_pos:aside_end])
        self.assertNotIn("embed.js", html)
        self.assertNotIn("instagram.json", html)

        home = json.loads((ROOT / "data" / "home.json").read_text(encoding="utf-8"))
        manifest = json.loads((ROOT / "data" / "archive" / "issues_manifest.json").read_text(encoding="utf-8"))
        rerendered = uhs.apply(html, home, manifest)
        self.assertIn('id="tube"', rerendered)

    def test_tube_css_uses_zero_new_colors(self):
        css = (ROOT / "styles.css").read_text(encoding="utf-8")
        start = css.index("MOO:TUBE — YouTube Shorts")
        end = css.index("CH · II  Market Pulse")
        tube_block = css[start:end]
        self.assertIsNone(re.search(r"#[0-9a-fA-F]{3,8}\b", tube_block))
        self.assertIsNone(re.search(r"\brgba?\s*\(", tube_block))

    def test_initial_youtube_json_matches_diag_contract(self):
        data = json.loads((ROOT / "data" / "youtube.json").read_text(encoding="utf-8"))
        self.assertEqual(data["channel_id"], "UCPq0u3k3-RVftkwA-UaE-Aw")
        self.assertEqual(data["latest"], {"summary": None, "ai": None})
        self.assertIn("2026-12-13", data["history"])
        day = data["history"]["2026-12-13"]
        self.assertIsNone(day["summary"])
        self.assertIsNone(day["ai"])
        ids = [x["id"] for x in day["other"]]
        self.assertEqual(ids, ["ZnC57dPjf9U", "-iJDMI6fr8g"])


class RssParserAndMergeUnitTests(unittest.TestCase):
    def test_parse_uush_and_initial_classification_to_other_only(self):
        entries = uy.parse_feed_xml(SAMPLE_UUSH_XML)
        self.assertEqual(len(entries), 2)
        ds = uy.merge_dataset(None, entries)
        self.assertEqual(ds["latest"], {"summary": None, "ai": None})
        self.assertEqual(list(ds["history"].keys()), ["2026-12-13"])
        self.assertEqual(len(ds["history"]["2026-12-13"]["other"]), 2)

    def test_prefix_classification_and_kst_date_rollover(self):
        entries = uy.parse_feed_xml(SAMPLE_STRUCTURED_XML)
        ds = uy.merge_dataset(None, entries)
        # 2026-12-13T16:30+00:00 == 2026-12-14 01:30 KST
        self.assertIn("2026-12-14", ds["history"])
        bucket = ds["history"]["2026-12-14"]
        self.assertEqual(bucket["summary"]["id"], "SumVid12345")
        self.assertEqual(bucket["ai"]["id"], "AiVid678901")
        self.assertEqual([x["id"] for x in bucket["other"]], ["MiscVid9999"])
        self.assertEqual(ds["latest"]["summary"]["id"], "SumVid12345")
        self.assertEqual(ds["latest"]["ai"]["id"], "AiVid678901")

    def test_uush_priority_and_channel_fallback(self):
        calls = []

        def fake_fetch(url, timeout):
            calls.append(url)
            if "playlist_id=UUSH" in url:
                raise RuntimeError("UUSH 500")
            return SAMPLE_UUSH_XML

        entries, src = uy.fetch_rss_entries(fetcher=fake_fetch)
        self.assertEqual(src, "channel")
        self.assertEqual(len(entries), 2)
        self.assertIn("playlist_id=UUSH", calls[0])
        self.assertIn("channel_id=UC", calls[1])

    def test_failure_or_zero_entries_preserves_existing_file(self):
        with tempfile.TemporaryDirectory() as td:
            out_path = Path(td) / "youtube.json"
            rss_path = Path(td) / "empty.xml"
            original = '{"sentinel": true}\n'
            out_path.write_text(original, encoding="utf-8")
            rss_path.write_text(EMPTY_XML, encoding="utf-8")
            rc = uy.main(["--rss-file", str(rss_path), "--output", str(out_path)])
            self.assertNotEqual(rc, 0)
            self.assertEqual(out_path.read_text(encoding="utf-8"), original)

    def test_merge_preserves_older_history_and_is_idempotent(self):
        base = uy.merge_dataset(None, uy.parse_feed_xml(SAMPLE_UUSH_XML))
        merged1 = uy.merge_dataset(base, uy.parse_feed_xml(SAMPLE_STRUCTURED_XML))
        merged2 = uy.merge_dataset(merged1, uy.parse_feed_xml(SAMPLE_STRUCTURED_XML))
        self.assertIn("2026-12-13", merged1["history"])
        self.assertIn("2026-12-14", merged1["history"])
        self.assertEqual(json.dumps(merged1, sort_keys=True), json.dumps(merged2, sort_keys=True))

    def test_network_parse_corrupt_existing_and_unchanged_never_overwrite(self):
        with tempfile.TemporaryDirectory() as td:
            out_path = Path(td) / "youtube.json"
            sentinel = '{"channel_id":"UCPq0u3k3-RVftkwA-UaE-Aw","latest":{"summary":null,"ai":null},"history":{}}\n'
            out_path.write_text(sentinel, encoding="utf-8", newline="\n")

            # 1) Network error on both UUSH and channel -> rc=1, untouched
            with mock.patch.object(uy.urllib.request, "urlopen", side_effect=urllib.error.URLError("down")):
                rc = uy.main(["--output", str(out_path)])
            self.assertEqual(rc, 1)
            self.assertEqual(out_path.read_text(encoding="utf-8"), sentinel)

            # 2) Malformed XML parse error -> rc=1, untouched
            bad_xml = Path(td) / "bad.xml"
            bad_xml.write_text("<feed><entry><unclosed>", encoding="utf-8")
            rc = uy.main(["--rss-file", str(bad_xml), "--output", str(out_path)])
            self.assertEqual(rc, 1)
            self.assertEqual(out_path.read_text(encoding="utf-8"), sentinel)

            # 3) Corrupt existing JSON (without --fresh) -> rc=1, preserved
            corrupt_sentinel = "{corrupt-json"
            out_path.write_text(corrupt_sentinel, encoding="utf-8")
            good_xml = Path(td) / "good.xml"
            good_xml.write_text(SAMPLE_UUSH_XML, encoding="utf-8")
            rc = uy.main(["--rss-file", str(good_xml), "--output", str(out_path)])
            self.assertEqual(rc, 1)
            self.assertEqual(out_path.read_text(encoding="utf-8"), corrupt_sentinel)

            # 4) Valid write followed by unchanged rerun -> os.replace skipped
            out_path.unlink()
            rc1 = uy.main(["--rss-file", str(good_xml), "--output", str(out_path)])
            self.assertEqual(rc1, 0)
            with mock.patch.object(uy.os, "replace") as mock_replace:
                rc2 = uy.main(["--rss-file", str(good_xml), "--output", str(out_path)])
            self.assertEqual(rc2, 0)
            mock_replace.assert_not_called()

    def test_classification_mismatch_preserves_existing_latest_summary_and_ai(self):
        existing = uy.merge_dataset(None, uy.parse_feed_xml(SAMPLE_STRUCTURED_XML))
        merged = uy.merge_dataset(existing, uy.parse_feed_xml(SAMPLE_UUSH_XML))
        self.assertEqual(merged["latest"]["summary"]["id"], "SumVid12345")
        self.assertEqual(merged["latest"]["ai"]["id"], "AiVid678901")
        self.assertEqual([x["id"] for x in merged["history"]["2026-12-13"]["other"]], ["ZnC57dPjf9U", "-iJDMI6fr8g"])

    def test_history_accumulates_beyond_rss_15_and_deduplicates_ids_across_dates(self):
        batch1 = [
            {
                "id": f"VidOld{i:05d}",
                "title": f"[요약] 과거 쇼츠 {i}",
                "published": f"2026-11-{(i % 20) + 1:02d}T09:00:00+09:00",
                "url": f"https://www.youtube.com/shorts/VidOld{i:05d}",
            }
            for i in range(15)
        ]
        batch2 = [
            {
                "id": f"VidNew{i:05d}",
                "title": f"[AI] 신규 쇼츠 {i}",
                "published": f"2026-12-{(i % 15) + 1:02d}T09:00:00+09:00",
                "url": f"https://www.youtube.com/shorts/VidNew{i:05d}",
            }
            for i in range(15)
        ]
        # Include a cross-date re-published / retitled duplicate of VidOld00000
        batch2.append(
            {
                "id": "VidOld00000",
                "title": "[AI] 재분류 이동 쇼츠",
                "published": "2026-12-15T10:00:00+09:00",
                "url": "https://www.youtube.com/shorts/VidOld00000",
            }
        )
        ds1 = uy.merge_dataset(None, batch1)
        ds2 = uy.merge_dataset(ds1, batch2)

        all_ids = []
        for b in ds2["history"].values():
            if b.get("summary"):
                all_ids.append(b["summary"]["id"])
            if b.get("ai"):
                all_ids.append(b["ai"]["id"])
            for o in b.get("other") or []:
                all_ids.append(o["id"])

        self.assertEqual(len(all_ids), len(set(all_ids)), "duplicate video ids in history")
        self.assertEqual(len(all_ids), 30)
        self.assertIn("2026-11-02", ds2["history"])
        self.assertNotIn("2026-11-01", ds2["history"])
        self.assertEqual(ds2["history"]["2026-12-15"]["ai"]["id"], "VidOld00000")


class YoutubeShortsPlaywrightTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pw = sync_playwright().start()
        cls.browser = cls.pw.chromium.launch()

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.pw.stop()

    def _open_page(self, base_url, path="/", width=1280, height=900):
        page = self.browser.new_page(viewport={"width": width, "height": height})
        console_errors = []
        page_errors = []

        def handle_route(route):
            url = route.request.url
            if url.startswith(base_url):
                route.continue_()
            elif "i.ytimg.com/" in url:
                route.fulfill(status=200, content_type="image/png", body=TINY_PNG)
            elif "youtube-nocookie.com/embed/" in url:
                route.fulfill(status=200, content_type="text/html", body="<!doctype html><title>yt</title><body>embed ok</body>")
            else:
                # Stub third-party fonts/GA4 cleanly offline without artificial net::ERR_FAILED console errors.
                ctype = "text/css" if "fonts.googleapis.com" in url else "application/javascript"
                route.fulfill(status=200, content_type=ctype, body="")

        page.route("**/*", handle_route)
        page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)
        page.on("pageerror", lambda err: page_errors.append(str(err)))
        page.goto(base_url + path, wait_until="networkidle", timeout=30000)
        page.wait_for_timeout(400)
        return page, console_errors, page_errors

    def test_initial_load_zero_iframes_click_mounts_nocookie_and_390_two_columns(self):
        with _served_site_copy() as (base_url, _):
            for width in (1280, 760, 390):
                page, console_errs, page_errs = self._open_page(base_url, "/", width=width)
                try:
                    self.assertEqual(page_errs, [], f"page errors at {width}: {page_errs}")
                    self.assertEqual(console_errs, [], f"console errors at {width}: {console_errs}")
                    overflow = page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
                    self.assertEqual(overflow, 0, f"horizontal overflow at {width}px")
                    self.assertEqual(page.locator("iframe").count(), 0, f"iframe count on load at {width}px")

                    rects = page.eval_on_selector_all(
                        "#tubeGrid .tube-card",
                        "els => els.map(e => { const r = e.getBoundingClientRect(); return {left:r.left, right:r.right, top:r.top, width:r.width}; })",
                    )
                    self.assertEqual(len(rects), 2, f"expected 2 cards at {width}px")
                    self.assertAlmostEqual(rects[0]["top"], rects[1]["top"], delta=2.0, msg=f"cards not side-by-side at {width}px")
                    self.assertGreater(rects[1]["left"], rects[0]["right"] - 1, f"cards overlap at {width}px")
                    badges = page.locator("#tubeGrid .tube-badge").all_text_contents()
                    self.assertEqual(badges, ["최신 쇼츠", "최신 쇼츠"], f"unexpected fallback badges at {width}px")
                    dates = page.locator("#tubeGrid .tube-card-date").all_text_contents()
                    self.assertEqual(dates, ["12.13", "12.13"])

                    media_ratio = page.eval_on_selector(
                        "#tubeGrid .tube-media",
                        "el => { const r = el.getBoundingClientRect(); return r.width / r.height; }",
                    )
                    self.assertAlmostEqual(media_ratio, 9 / 16, delta=0.03)

                    ellipsis_style = page.eval_on_selector(
                        "#tubeGrid .tube-card-title",
                        "el => { const s = getComputedStyle(el); return {ws: s.whiteSpace, ov: s.overflow, to: s.textOverflow}; }",
                    )
                    self.assertEqual(ellipsis_style, {"ws": "nowrap", "ov": "hidden", "to": "ellipsis"})
                    self.assertEqual(
                        page.locator("#tubeMore").get_attribute("href"),
                        "https://www.youtube.com/@mooconomy/shorts",
                    )
                    insta = page.locator('#tube a[href*="instagram.com"]')
                    self.assertEqual(insta.count(), 1, f"expected 1 instagram link at {width}px")
                    self.assertEqual(insta.get_attribute("href"), "https://www.instagram.com/mooconomy/")
                    self.assertEqual(insta.get_attribute("target"), "_blank")
                    self.assertEqual(insta.get_attribute("rel"), "noopener")
                    self.assertEqual(insta.text_content(), "뉴스카드는 인스타그램에서 →")

                    if width == 1280:
                        heights = page.evaluate(
                            """() => {
                                const cg = document.querySelector('.cover-grid');
                                const cs = document.querySelector('.cover-story');
                                const ca = document.querySelector('.cover-aside');
                                const at = document.querySelector('.ac-tube');
                                cg.style.alignItems = 'start';
                                at.style.flex = '0 0 auto';
                                const res = {
                                    csH: cs.getBoundingClientRect().height,
                                    caH: ca.getBoundingClientRect().height,
                                };
                                cg.style.alignItems = '';
                                at.style.flex = '';
                                return res;
                            }"""
                        )
                        self.assertLessEqual(heights["caH"], heights["csH"] + 1)

                        page.locator("#tubeGrid .tube-stage").first.click()
                        page.wait_for_timeout(300)
                        self.assertEqual(page.locator("iframe").count(), 1)
                        src = page.locator("#tubeGrid iframe").first.get_attribute("src")
                        self.assertTrue(src.startswith("https://www.youtube-nocookie.com/embed/ZnC57dPjf9U"), src)
                finally:
                    page.close()

    def test_missing_corrupt_and_empty_history_fallbacks(self):
        cases = [
            ("missing", lambda root: (root / "data" / "youtube.json").unlink()),
            ("corrupt", lambda root: (root / "data" / "youtube.json").write_text("{broken json", encoding="utf-8")),
            (
                "empty_history",
                lambda root: (root / "data" / "youtube.json").write_text(
                    json.dumps({"channel_id": "UCPq0u3k3-RVftkwA-UaE-Aw", "latest": {"summary": None, "ai": None}, "history": {}}),
                    encoding="utf-8",
                ),
            ),
        ]
        for name, mutate in cases:
            with self.subTest(case=name), _served_site_copy(mutate) as (base_url, _):
                page, console_errs, page_errs = self._open_page(base_url, "/", width=1280)
                try:
                    self.assertEqual(page_errs, [], f"{name} page errors: {page_errs}")
                    if name != "missing":
                        self.assertEqual(console_errs, [], f"{name} console errors: {console_errs}")
                    self.assertEqual(page.locator("iframe").count(), 0)
                    self.assertEqual(page.locator("#tubeGrid .tube-channel-card").count(), 1)
                    self.assertEqual(page.locator("#tubeGrid .tube-stage").count(), 0)
                finally:
                    page.close()

    def test_summary_only_and_date_heading_and_archive_play_links(self):
        yesterday_kst = (dt.datetime.now(uy.KST) - dt.timedelta(days=1)).strftime("%Y-%m-%d")
        sample = {
            "channel_id": "UCPq0u3k3-RVftkwA-UaE-Aw",
            "channel_url": "https://www.youtube.com/@mooconomy",
            "latest": {
                "summary": {
                    "id": "ZnC57dPjf9U",
                    "title": "[요약] 237조 원 빠져나갔다, 외국인 사상 최대 이탈 #Shorts",
                    "published": f"{yesterday_kst}T09:05:00+09:00",
                    "url": "https://www.youtube.com/shorts/ZnC57dPjf9U",
                },
                "ai": None,
            },
            "history": {
                "2026-12-12": {
                    "summary": {
                        "id": "ZnC57dPjf9U",
                        "title": "[요약] 12월 12일 발행판 쇼츠",
                        "published": "2026-12-12T09:05:00+09:00",
                        "url": "https://www.youtube.com/shorts/ZnC57dPjf9U",
                    },
                    "ai": None,
                }
            },
        }

        def mutate(root: Path):
            (root / "data" / "youtube.json").write_text(json.dumps(sample, ensure_ascii=False), encoding="utf-8")

        with _served_site_copy(mutate) as (base_url, _):
            # Homepage check
            page, console_errs, page_errs = self._open_page(base_url, "/", width=390)
            try:
                self.assertEqual(page_errs, [])
                self.assertEqual(console_errs, [])
                self.assertEqual(page.locator("#tubeHeading").text_content(), "MOO:TUBE · 오늘의 쇼츠")
                self.assertEqual(page.locator("#tubeGrid .tube-stage").count(), 1)
                self.assertEqual(page.locator("#tubeGrid .tube-card-channel").count(), 1)
                # The Archive (#dailyRecent) has ▶ link for 2026-12-12
                arch_link = page.locator("#dailyRecent a.rc-tube-link").first
                self.assertEqual(arch_link.text_content(), "▶")
                self.assertEqual(arch_link.get_attribute("href"), "https://www.youtube.com/shorts/ZnC57dPjf9U")
            finally:
                page.close()

            # /archive/ page check (also verifies #42 retired MOO:Q link preserved)
            arch_page, a_console, a_page_errs = self._open_page(base_url, "/archive/", width=1280)
            try:
                self.assertEqual(a_page_errs, [])
                self.assertEqual(a_console, [])
                tl_link = arch_page.locator(".timeline .tl-tube-link").first
                self.assertEqual(tl_link.text_content(), "▶")
                self.assertEqual(tl_link.get_attribute("href"), "https://www.youtube.com/shorts/ZnC57dPjf9U")
                self.assertEqual(arch_page.locator(".timeline .tl-tube-link").count(), 1)
                retired = arch_page.locator("p.arch-retired a")
                self.assertEqual(retired.count(), 1)
                self.assertEqual(retired.text_content(), "MOO:Q 질문 기록(종료)")
                self.assertEqual(retired.get_attribute("href"), "/questions/")
            finally:
                arch_page.close()


    def test_unprefixed_two_shorts_when_latest_empty_shows_latest_shorts_label(self):
        sample = {
            "channel_id": "UCPq0u3k3-RVftkwA-UaE-Aw",
            "channel_url": "https://www.youtube.com/@mooconomy",
            "latest": {"summary": None, "ai": None},
            "history": {
                "2026-12-13": {
                    "summary": None,
                    "ai": None,
                    "other": [
                        {
                            "id": "ZnC57dPjf9U",
                            "title": "237조 원 빠져나갔다, 외국인 사상 최대 이탈 #Shorts",
                            "published": "2026-12-13T10:05:35+00:00",
                            "url": "https://www.youtube.com/shorts/ZnC57dPjf9U",
                        },
                        {
                            "id": "-iJDMI6fr8g",
                            "title": "한국 AI 비서 전쟁, 이제 진짜 시작입니다 #Shorts",
                            "published": "2026-12-13T10:04:01+00:00",
                            "url": "https://www.youtube.com/shorts/-iJDMI6fr8g",
                        },
                    ],
                },
                "2026-12-11": {
                    "summary": None,
                    "ai": None,
                    "other": [
                        {
                            "id": "OldVid12345",
                            "title": "이전 접두 없는 쇼츠 #Shorts",
                            "published": "2026-12-11T09:00:00+00:00",
                            "url": "https://www.youtube.com/shorts/OldVid12345",
                        }
                    ],
                },
            },
        }

        def mutate(root: Path):
            (root / "data" / "youtube.json").write_text(json.dumps(sample, ensure_ascii=False), encoding="utf-8")

        with _served_site_copy(mutate) as (base_url, _):
            page, console_errs, page_errs = self._open_page(base_url, "/", width=1280)
            try:
                self.assertEqual(page_errs, [])
                self.assertEqual(console_errs, [])
                self.assertEqual(page.locator("#tubeHeading").text_content(), "MOO:TUBE · 최신 쇼츠")
                self.assertEqual(page.locator("iframe").count(), 0)
                self.assertEqual(page.locator("#tubeGrid .tube-card").count(), 2)
                self.assertEqual(page.locator("#tubeGrid .tube-badge").all_text_contents(), ["최신 쇼츠", "최신 쇼츠"])
                self.assertEqual(page.locator("#tubeGrid .tube-card-date").all_text_contents(), ["12.13", "12.13"])
                self.assertIn("12.13", page.locator("#tubeDateBadge").text_content())
                page.locator("#tubeGrid .tube-stage").nth(1).click()
                page.wait_for_timeout(250)
                self.assertEqual(page.locator("iframe").count(), 1)
                self.assertTrue(
                    page.locator("#tubeGrid iframe").first.get_attribute("src").startswith(
                        "https://www.youtube-nocookie.com/embed/-iJDMI6fr8g"
                    )
                )
            finally:
                page.close()

    def test_instagram_link_hidden_when_handle_empty(self):
        def mutate(root: Path):
            js_path = root / "home-data.js"
            src = js_path.read_text(encoding="utf-8")
            updated = src.replace("var INSTAGRAM_HANDLE = 'mooconomy';", "var INSTAGRAM_HANDLE = '';", 1)
            self.assertNotEqual(src, updated, "INSTAGRAM_HANDLE constant not found in home-data.js")
            js_path.write_text(updated, encoding="utf-8")

        with _served_site_copy(mutate) as (base_url, _):
            page, console_errs, page_errs = self._open_page(base_url, "/", width=1280)
            try:
                self.assertEqual(page_errs, [])
                self.assertEqual(console_errs, [])
                self.assertEqual(page.locator('#tube a[href*="instagram.com"]').count(), 0)
                self.assertEqual(page.locator("#tubeInsta").count(), 0)
                self.assertEqual(page.locator("#tubeMore").count(), 1)
            finally:
                page.close()


if __name__ == "__main__":
    unittest.main()
