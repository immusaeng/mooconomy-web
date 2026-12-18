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
import struct
import sys
import tempfile
import threading
import unittest
import urllib.error
import zlib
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

def _make_solid_png(width: int, height: int, rgb=(26, 22, 19)) -> bytes:
    """Minimal solid-color PNG for offline thumbnail stubs (naturalWidth > 120 avoids 120px YouTube 404 stub)."""
    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    row = b"\x00" + bytes(rgb) * width
    raw = row * height
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


# Valid 180x320 (9:16) dark PNG for normal offline-safe thumbnail interception.
VALID_THUMB_PNG = _make_solid_png(180, 320)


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

    def test_oembed_check_excludes_404_only_and_keeps_200_5xx_network_errors(self):
        def fake_fetch(url, timeout):
            if "DeadVid0404" in url:
                raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
            if "SrvErr0503" in url:
                raise urllib.error.HTTPError(url, 503, "Service Unavailable", {}, None)
            if "NetErr0001" in url:
                raise urllib.error.URLError("timed out")
            return '{"title":"ok"}'

        self.assertFalse(uy.check_video_playable("DeadVid0404", fetcher=fake_fetch))
        self.assertTrue(uy.check_video_playable("OkVid00200", fetcher=fake_fetch))
        self.assertTrue(uy.check_video_playable("SrvErr0503", fetcher=fake_fetch))
        self.assertTrue(uy.check_video_playable("NetErr0001", fetcher=fake_fetch))

    def test_oembed_404_excluded_from_latest_but_preserved_in_history(self):
        entries = [
            {
                "id": "DeadSum404",
                "title": "[요약] 삭제된 최신 쇼츠 #Shorts",
                "published": "2026-12-18T09:00:00+09:00",
                "url": "https://www.youtube.com/shorts/DeadSum404",
            },
            {
                "id": "LiveSum200",
                "title": "[요약] 정상 이전 쇼츠 #Shorts",
                "published": "2026-12-17T09:00:00+09:00",
                "url": "https://www.youtube.com/shorts/LiveSum200",
            },
            {
                "id": "NetErrAi01",
                "title": "[AI] 5xx 오류지만 제외하면 안 되는 쇼츠 #Shorts",
                "published": "2026-12-18T09:05:00+09:00",
                "url": "https://www.youtube.com/shorts/NetErrAi01",
            },
        ]

        def fake_fetch(url, timeout):
            if "DeadSum404" in url:
                raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
            if "NetErrAi01" in url:
                raise urllib.error.HTTPError(url, 502, "Bad Gateway", {}, None)
            return '{"title":"ok"}'

        annotated = uy.annotate_playability(
            entries,
            oembed_checker=lambda vid, t: uy.check_video_playable(vid, t, fetcher=fake_fetch),
        )
        ds = uy.merge_dataset(None, annotated)

        # 404 video is preserved in history with playable=False
        self.assertIn("2026-12-18", ds["history"])
        self.assertEqual(ds["history"]["2026-12-18"]["summary"]["id"], "DeadSum404")
        self.assertIs(ds["history"]["2026-12-18"]["summary"]["playable"], False)
        # latest.summary skips 404 video and picks LiveSum200
        self.assertEqual(ds["latest"]["summary"]["id"], "LiveSum200")
        self.assertNotIn("playable", ds["latest"]["summary"])
        # Non-404 (502) video is NOT excluded
        self.assertEqual(ds["latest"]["ai"]["id"], "NetErrAi01")
        self.assertNotIn("playable", ds["latest"]["ai"])

        # CLI --rss-file --check-oembed path preserves idempotency (no overwrite when unchanged)
        with tempfile.TemporaryDirectory() as td:
            rss_path = Path(td) / "feed.xml"
            out_path = Path(td) / "youtube.json"
            rss_path.write_text(SAMPLE_STRUCTURED_XML, encoding="utf-8")
            checker = lambda vid, t: vid != "SumVid12345"
            rc1 = uy.main(["--rss-file", str(rss_path), "--output", str(out_path), "--check-oembed"], oembed_checker=checker)
            self.assertEqual(rc1, 0)
            written = json.loads(out_path.read_text(encoding="utf-8"))
            self.assertIsNone(written["latest"]["summary"])
            self.assertIs(written["history"]["2026-12-14"]["summary"]["playable"], False)
            self.assertEqual(written["latest"]["ai"]["id"], "AiVid678901")
            with mock.patch.object(uy.os, "replace") as mock_replace:
                rc2 = uy.main(["--rss-file", str(rss_path), "--output", str(out_path), "--check-oembed"], oembed_checker=checker)
            self.assertEqual(rc2, 0)
            mock_replace.assert_not_called()

    def test_history_only_404_recheck_marks_playable_false_keeps_non404_and_caps_calls(self):
        # Build existing youtube.json with 40 history-only videos (absent from RSS),
        # including: (1) a 404 summary video, (2) a 404 other video, (3) a 503 error video,
        # and (4) an already-marked playable:false video (must not be re-queried).
        existing_entries = [
            {
                "id": "HistDead001",
                "title": "[요약] RSS에서 빠진 삭제 쇼츠 #Shorts",
                "published": "2026-12-18T09:10:00+09:00",
                "url": "https://www.youtube.com/shorts/HistDead001",
            },
            {
                "id": "HistDead002",
                "title": "RSS에서 빠진 삭제 일반 쇼츠 #Shorts",
                "published": "2026-12-18T09:05:00+09:00",
                "url": "https://www.youtube.com/shorts/HistDead002",
            },
            {
                "id": "HistErr503a",
                "title": "[AI] 일시 503 오류 쇼츠 #Shorts",
                "published": "2026-12-18T09:00:00+09:00",
                "url": "https://www.youtube.com/shorts/HistErr503a",
            },
            {
                "id": "AlreadyDead",
                "title": "이미 playable:false 마킹된 쇼츠 #Shorts",
                "published": "2026-12-17T09:00:00+09:00",
                "url": "https://www.youtube.com/shorts/AlreadyDead",
                "playable": False,
            },
        ]
        # Add 36 more playable older history videos so total unchecked playable in history = 39 > HISTORY_RECHECK_LIMIT (30)
        for i in range(36):
            day = 16 - (i // 3)
            hour = 9 + (i % 3)
            existing_entries.append(
                {
                    "id": f"HistOld{i:04d}",
                    "title": f"과거 정상 쇼츠 {i} #Shorts",
                    "published": f"2026-12-{day:02d}T{hour:02d}:00:00+09:00",
                    "url": f"https://www.youtube.com/shorts/HistOld{i:04d}",
                }
            )
        existing_ds = uy.merge_dataset(None, existing_entries)

        # RSS has only 2 brand-new videos (none of the 40 existing history videos are in RSS)
        rss_xml = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns:yt="http://www.youtube.com/xml/schemas/2015" xmlns="http://www.w3.org/2005/Atom">
 <entry>
  <yt:videoId>FreshRss001</yt:videoId>
  <title>신규 RSS 쇼츠 1 #Shorts</title>
  <link rel="alternate" href="https://www.youtube.com/shorts/FreshRss001"/>
  <published>2026-12-19T00:10:00+00:00</published>
 </entry>
 <entry>
  <yt:videoId>FreshRss002</yt:videoId>
  <title>신규 RSS 쇼츠 2 #Shorts</title>
  <link rel="alternate" href="https://www.youtube.com/shorts/FreshRss002"/>
  <published>2026-12-19T00:05:00+00:00</published>
 </entry>
</feed>
"""
        called_ids: list[str] = []

        def fake_fetch(url, timeout):
            if "HistDead001" in url or "HistDead002" in url:
                raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
            if "HistErr503a" in url:
                raise urllib.error.HTTPError(url, 503, "Service Unavailable", {}, None)
            return '{"title":"ok"}'

        def spy_checker(vid, timeout):
            called_ids.append(vid)
            return uy.check_video_playable(vid, timeout, fetcher=fake_fetch)

        with tempfile.TemporaryDirectory() as td:
            rss_path = Path(td) / "rss.xml"
            out_path = Path(td) / "youtube.json"
            rss_path.write_text(rss_xml, encoding="utf-8")
            out_path.write_text(json.dumps(existing_ds, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

            rc = uy.main(["--rss-file", str(rss_path), "--output", str(out_path), "--check-oembed"], oembed_checker=spy_checker)
            self.assertEqual(rc, 0)

            updated = json.loads(out_path.read_text(encoding="utf-8"))
            # 1) History-only 404 videos are now marked playable:false and preserved in history
            self.assertIs(updated["history"]["2026-12-18"]["summary"]["playable"], False)
            other_by_id = {o["id"]: o for o in updated["history"]["2026-12-18"]["other"]}
            self.assertIs(other_by_id["HistDead002"]["playable"], False)
            # latest.summary dropped the now-404 HistDead001
            self.assertIsNone(updated["latest"]["summary"])
            # 2) Non-404 (503) video stays playable (not excluded)
            self.assertNotIn("playable", updated["history"]["2026-12-18"]["ai"])
            self.assertEqual(updated["latest"]["ai"]["id"], "HistErr503a")
            # 3) Already-marked playable:false item was NOT re-queried
            self.assertNotIn("AlreadyDead", called_ids)
            # 4) Call cap strictly enforced: 2 RSS + HISTORY_RECHECK_LIMIT (30) == 32 (<= 45)
            self.assertEqual(len(called_ids), 2 + uy.HISTORY_RECHECK_LIMIT)
            self.assertEqual(len(called_ids), len(set(called_ids)), "duplicate oEmbed checks for same video id")

            # 5) Second run with same inputs makes no changes -> os.replace skipped
            with mock.patch.object(uy.os, "replace") as mock_replace:
                rc2 = uy.main(["--rss-file", str(rss_path), "--output", str(out_path), "--check-oembed"], oembed_checker=spy_checker)
            self.assertEqual(rc2, 0)
            mock_replace.assert_not_called()


class YoutubeShortsPlaywrightTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pw = sync_playwright().start()
        cls.browser = cls.pw.chromium.launch()

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.pw.stop()

    def _open_page(self, base_url, path="/", width=1280, height=900, timezone_id="Asia/Seoul", init_script=None, ytimg_handler=None):
        context = self.browser.new_context(viewport={"width": width, "height": height}, timezone_id=timezone_id)
        if init_script:
            context.add_init_script(init_script)
        page = context.new_page()
        console_errors = []
        page_errors = []

        def handle_route(route):
            url = route.request.url
            if url.startswith(base_url):
                route.continue_()
            elif "i.ytimg.com/" in url:
                if ytimg_handler is not None:
                    ytimg_handler(route, url)
                else:
                    route.fulfill(status=200, content_type="image/png", body=VALID_THUMB_PNG)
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
        return context, page, console_errors, page_errors

    @staticmethod
    def _make_dataset(videos, latest_summary=None, latest_ai=None):
        history = {}
        for v in videos:
            d = dt.datetime.fromisoformat(v["published"]).astimezone(uy.KST).strftime("%Y-%m-%d")
            bucket = history.setdefault(d, {"summary": None, "ai": None, "other": []})
            bucket["other"].append(v)
        return {
            "channel_id": "UCPq0u3k3-RVftkwA-UaE-Aw",
            "channel_url": "https://www.youtube.com/@mooconomy",
            "latest": {"summary": latest_summary, "ai": latest_ai},
            "history": history,
        }

    def test_initial_load_zero_iframes_click_mounts_nocookie_and_responsive_four_cards(self):
        with _served_site_copy() as (base_url, _):
            for width in (1280, 1100, 1025, 760, 390):
                ctx, page, console_errs, page_errs = self._open_page(base_url, "/", width=width)
                try:
                    self.assertEqual(page_errs, [], f"page errors at {width}: {page_errs}")
                    self.assertEqual(console_errs, [], f"console errors at {width}: {console_errs}")
                    overflow = page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
                    self.assertEqual(overflow, 0, f"horizontal overflow at {width}px")
                    self.assertEqual(page.locator("iframe").count(), 0, f"iframe count on load at {width}px")

                    rects = page.eval_on_selector_all(
                        "#tubeGrid .tube-card",
                        "els => els.map(e => { const r = e.getBoundingClientRect(); const f = e.querySelector('.tube-card-foot'); return {left:r.left, right:r.right, top:r.top, bottom:r.bottom, width:r.width, footOverflow: f ? f.scrollWidth - f.clientWidth : 0}; })",
                    )
                    self.assertEqual(len(rects), 4, f"expected 4 cards at {width}px")
                    self.assertEqual(page.locator("#tubeGrid .tube-channel-card").count(), 0)

                    # All 4 cards must have identical width and zero footer overflow
                    for r in rects:
                        self.assertLessEqual(r["footOverflow"], 0, f"footer overflow at {width}px: {r}")
                    for r in rects[1:]:
                        self.assertAlmostEqual(r["width"], rects[0]["width"], delta=1.5, msg=f"unequal widths at {width}px: {rects}")

                    grid_box = page.eval_on_selector(
                        "#tubeGrid",
                        "el => { const r = el.getBoundingClientRect(); const p = el.parentElement; const ps = getComputedStyle(p); const pr = p.getBoundingClientRect(); return {gl: r.left, gr: r.right, gw: r.width, innerW: pr.width - parseFloat(ps.paddingLeft) - parseFloat(ps.paddingRight)}; }",
                    )
                    self.assertAlmostEqual(grid_box["gw"], grid_box["innerW"], delta=2.0, msg=f"grid not full width at {width}px: {grid_box}")

                    if width >= 1100:
                        for i in range(1, 4):
                            self.assertAlmostEqual(rects[0]["top"], rects[i]["top"], delta=2.0, msg=f"card {i} not in single row at {width}px")
                            self.assertGreater(rects[i]["left"], rects[i - 1]["right"] - 1, f"cards overlap at {width}px")
                        self.assertAlmostEqual(rects[0]["left"], grid_box["gl"], delta=2.0)
                        self.assertAlmostEqual(rects[3]["right"], grid_box["gr"], delta=2.0)
                    else:
                        # <=1099px (1025, 760, 390): 2x2 grid
                        self.assertAlmostEqual(rects[0]["top"], rects[1]["top"], delta=2.0, msg=f"row 1 broken at {width}px")
                        self.assertAlmostEqual(rects[2]["top"], rects[3]["top"], delta=2.0, msg=f"row 2 broken at {width}px")
                        self.assertGreater(rects[2]["top"], rects[0]["bottom"] - 1, f"rows overlap at {width}px")
                        self.assertGreater(rects[1]["left"], rects[0]["right"] - 1, f"row 1 overlap at {width}px")
                        self.assertGreater(rects[3]["left"], rects[2]["right"] - 1, f"row 2 overlap at {width}px")

                    # All 4 cards preserve 9:16 ratio, 2-line clamp with keep-all, and '유튜브 ↗' link
                    media_ratio = page.eval_on_selector(
                        "#tubeGrid .tube-media",
                        "el => { const r = el.getBoundingClientRect(); return r.width / r.height; }",
                    )
                    self.assertAlmostEqual(media_ratio, 9 / 16, delta=0.03)

                    clamp_style = page.eval_on_selector(
                        "#tubeGrid .tube-card-title",
                        "el => { const s = getComputedStyle(el); return {ov: s.overflow, lc: s.webkitLineClamp, wb: s.wordBreak}; }",
                    )
                    self.assertEqual(clamp_style, {"ov": "hidden", "lc": "2", "wb": "keep-all"})
                    self.assertEqual(page.locator("#tubeGrid .tube-card-ext").all_text_contents(), ["유튜브 ↗"] * 4)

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
                        # Play button must be compact (<=20px) and positioned in bottom-right corner (not covering center text)
                        play_geom = page.eval_on_selector(
                            "#tubeGrid .tube-stage",
                            "el => { const sr = el.getBoundingClientRect(); const pr = el.querySelector('.tube-play').getBoundingClientRect(); return {w: pr.width, h: pr.height, cx: (pr.left + pr.right) / 2 - sr.left, cy: (pr.top + pr.bottom) / 2 - sr.top, sw: sr.width, sh: sr.height}; }",
                        )
                        self.assertLessEqual(play_geom["w"], 20.5)
                        self.assertLessEqual(play_geom["h"], 20.5)
                        self.assertGreater(play_geom["cx"], play_geom["sw"] * 0.65)
                        self.assertGreater(play_geom["cy"], play_geom["sh"] * 0.75)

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

                        first_id = page.locator("#tubeGrid .tube-stage").first.get_attribute("data-yt-id")
                        page.locator("#tubeGrid .tube-stage").first.click()
                        page.wait_for_timeout(300)
                        self.assertEqual(page.locator("iframe").count(), 1)
                        src = page.locator("#tubeGrid iframe").first.get_attribute("src")
                        self.assertTrue(src.startswith(f"https://www.youtube-nocookie.com/embed/{first_id}"), src)
                finally:
                    ctx.close()

    def test_thumbnail_404_hides_broken_card_and_backfills_next_candidate_and_late_error(self):
        five_vids = [
            {
                "id": f"TubeBack00{i}",
                "title": f"쇼츠 후보 영상 {i} 제목 테스트 #Shorts",
                "published": f"2026-12-1{8 - i}T09:00:00+09:00",
                "url": f"https://www.youtube.com/shorts/TubeBack00{i}",
            }
            for i in range(5)
        ]

        # 1) 5 videos where #0 returns 404 -> #0 removed from DOM, #4 backfilled -> 4 clean equal-width cards in 1 row
        sample5 = self._make_dataset(five_vids)
        with _served_site_copy(
            lambda root: (root / "data" / "youtube.json").write_text(json.dumps(sample5, ensure_ascii=False), encoding="utf-8")
        ) as (base_url, _):
            def ytimg_404_first(route, url):
                if "/TubeBack000/" in url:
                    route.fulfill(status=404, content_type="text/plain", body="not found")
                else:
                    route.fulfill(status=200, content_type="image/png", body=VALID_THUMB_PNG)

            ctx, page, console_errs, page_errs = self._open_page(base_url, "/", width=1280, ytimg_handler=ytimg_404_first)
            try:
                page.wait_for_timeout(300)
                self.assertEqual(page_errs, [])
                self.assertEqual(page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth"), 0)
                ids = page.eval_on_selector_all("#tubeGrid .tube-stage", "els => els.map(e => e.dataset.ytId)")
                self.assertEqual(ids, ["TubeBack001", "TubeBack002", "TubeBack003", "TubeBack004"])
                self.assertEqual(page.locator("#tubeGrid .tube-channel-card").count(), 0)
                # Zero broken images on screen, all 4 equal width in single row
                img_states = page.eval_on_selector_all(
                    "#tubeGrid .tube-card",
                    "els => els.map(e => { const r = e.getBoundingClientRect(); const img = e.querySelector('img.tube-thumb'); return {w: r.width, top: r.top, ok: !!(img && img.complete && img.naturalWidth > 120)}; })",
                )
                self.assertEqual(len(img_states), 4)
                for st in img_states:
                    self.assertTrue(st["ok"], f"broken image remained: {st}")
                    self.assertAlmostEqual(st["w"], img_states[0]["w"], delta=1.5)
                    self.assertAlmostEqual(st["top"], img_states[0]["top"], delta=2.0)
                # Clicking a surviving card still mounts youtube-nocookie iframe
                page.locator("#tubeGrid .tube-stage").first.click()
                page.wait_for_timeout(250)
                self.assertEqual(page.locator("iframe").count(), 1)
                self.assertTrue(
                    page.locator("#tubeGrid iframe").first.get_attribute("src").startswith(
                        "https://www.youtube-nocookie.com/embed/TubeBack001"
                    )
                )
            finally:
                ctx.close()

        # 2) 4 videos where #0 returns 404 (no 5th candidate) -> 3 cards + 1 channel card, 0 broken cards
        sample4 = self._make_dataset(five_vids[:4])
        with _served_site_copy(
            lambda root: (root / "data" / "youtube.json").write_text(json.dumps(sample4, ensure_ascii=False), encoding="utf-8")
        ) as (base_url, _):
            ctx, page, console_errs, page_errs = self._open_page(base_url, "/", width=1280, ytimg_handler=ytimg_404_first)
            try:
                page.wait_for_timeout(300)
                self.assertEqual(page_errs, [])
                self.assertEqual(page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth"), 0)
                ids = page.eval_on_selector_all("#tubeGrid .tube-stage", "els => els.map(e => e.dataset.ytId)")
                self.assertEqual(ids, ["TubeBack001", "TubeBack002", "TubeBack003"])
                self.assertEqual(page.locator("#tubeGrid .tube-channel-card").count(), 1)
                self.assertEqual(page.locator("#tubeGrid").get_attribute("data-tube-count"), "3")
            finally:
                ctx.close()

        # 3) Late error after initial render -> removes failed card and backfills #4 cleanly
        with _served_site_copy(
            lambda root: (root / "data" / "youtube.json").write_text(json.dumps(sample5, ensure_ascii=False), encoding="utf-8")
        ) as (base_url, _):
            ctx, page, console_errs, page_errs = self._open_page(base_url, "/", width=1280)
            try:
                self.assertEqual(page_errs, [])
                self.assertEqual(console_errs, [])
                self.assertEqual(
                    page.eval_on_selector_all("#tubeGrid .tube-stage", "els => els.map(e => e.dataset.ytId)"),
                    ["TubeBack000", "TubeBack001", "TubeBack002", "TubeBack003"],
                )
                # Fire late error on card #1 after render
                page.evaluate("document.querySelectorAll('#tubeGrid img.tube-thumb')[1].dispatchEvent(new Event('error'))")
                page.wait_for_timeout(250)
                self.assertEqual(
                    page.eval_on_selector_all("#tubeGrid .tube-stage", "els => els.map(e => e.dataset.ytId)"),
                    ["TubeBack000", "TubeBack002", "TubeBack003", "TubeBack004"],
                )
                self.assertEqual(page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth"), 0)
            finally:
                ctx.close()

        # 4) playable: false in youtube.json is skipped before rendering (0 requests for it, 0 console errors)
        flagged_vids = [dict(v) for v in five_vids]
        flagged_vids[0]["playable"] = False
        sample_flagged = self._make_dataset(flagged_vids)
        requested_urls: list[str] = []

        def track_ytimg(route, url):
            requested_urls.append(url)
            route.fulfill(status=200, content_type="image/png", body=VALID_THUMB_PNG)

        with _served_site_copy(
            lambda root: (root / "data" / "youtube.json").write_text(json.dumps(sample_flagged, ensure_ascii=False), encoding="utf-8")
        ) as (base_url, _):
            ctx, page, console_errs, page_errs = self._open_page(base_url, "/", width=1280, ytimg_handler=track_ytimg)
            try:
                self.assertEqual(page_errs, [])
                self.assertEqual(console_errs, [])
                self.assertEqual(
                    page.eval_on_selector_all("#tubeGrid .tube-stage", "els => els.map(e => e.dataset.ytId)"),
                    ["TubeBack001", "TubeBack002", "TubeBack003", "TubeBack004"],
                )
                self.assertFalse(any("TubeBack000" in u for u in requested_urls), f"fetched unplayable video: {requested_urls}")
            finally:
                ctx.close()

    def test_video_counts_0_2_4_6_and_dedup_and_new_badge_rules(self):
        today_kst = dt.datetime.now(uy.KST).strftime("%Y-%m-%d")
        yday_kst = (dt.datetime.now(uy.KST) - dt.timedelta(days=1)).strftime("%Y-%m-%d")
        today_md = f"{today_kst[5:7]}.{today_kst[8:10]}"
        yday_md = f"{yday_kst[5:7]}.{yday_kst[8:10]}"

        all_six = [
            {
                "id": f"VidCase000{i}",
                "title": f"쇼츠 테스트 제목 {i} 긴 문장 두 줄 말줄임 검증용 텍스트 #Shorts",
                "published": (
                    f"{today_kst}T09:0{6 - i}:00+09:00" if i < 2 else f"{yday_kst}T09:0{6 - i}:00+09:00"
                ),
                "url": f"https://www.youtube.com/shorts/VidCase000{i}",
            }
            for i in range(6)
        ]

        cases = [
            (0, [], 0, 1, None, None),
            (2, all_six[:2], 2, 1, None, None),
            (4, all_six[:4], 4, 0, None, None),
            # 6 videos plus a duplicate in latest.summary -> still top 4 unique cards
            (6, all_six, 4, 0, all_six[0], all_six[1]),
        ]

        for total_in, vids, exp_cards, exp_channel, lat_sum, lat_ai in cases:
            sample = self._make_dataset(vids, latest_summary=lat_sum, latest_ai=lat_ai)

            def mutate(root: Path, data=sample):
                (root / "data" / "youtube.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

            with self.subTest(input_count=total_in), _served_site_copy(mutate) as (base_url, _):
                ctx, page, console_errs, page_errs = self._open_page(base_url, "/", width=1280)
                try:
                    self.assertEqual(page_errs, [])
                    self.assertEqual(console_errs, [])
                    self.assertEqual(page.locator("#tubeGrid .tube-card").count(), exp_cards)
                    self.assertEqual(page.locator("#tubeGrid .tube-stage").count(), exp_cards)
                    self.assertEqual(page.locator("#tubeGrid .tube-channel-card").count(), exp_channel)
                    if exp_cards > 0:
                        # Card 0 is today KST -> ONLY card 0 gets 'NEW' badge (even though card 1 is also today KST)
                        badges = page.locator("#tubeGrid .tube-badge").all_text_contents()
                        self.assertEqual(badges, ["NEW"])
                        self.assertEqual(page.locator("#tubeGrid .tube-card").first.locator(".tube-badge").count(), 1)
                        self.assertEqual(page.locator("#tubeGrid .tube-card").nth(1).locator(".tube-badge").count(), 0)
                        dates = page.locator("#tubeGrid .tube-card-date").all_text_contents()
                        self.assertEqual(dates[:2], [today_md, today_md])
                        if exp_cards == 4:
                            self.assertEqual(dates[2:], [yday_md, yday_md])
                        ids = page.eval_on_selector_all("#tubeGrid .tube-stage", "els => els.map(e => e.dataset.ytId)")
                        self.assertEqual(len(ids), len(set(ids)), "duplicate video ids rendered")
                        self.assertEqual(ids, [f"VidCase000{i}" for i in range(exp_cards)])

                        # Check height <= left column and equal width for cards
                        heights = page.evaluate(
                            """() => {
                                const cg = document.querySelector('.cover-grid');
                                const cs = document.querySelector('.cover-story');
                                const ca = document.querySelector('.cover-aside');
                                const at = document.querySelector('.ac-tube');
                                cg.style.alignItems = 'start';
                                at.style.flex = '0 0 auto';
                                const res = { csH: cs.getBoundingClientRect().height, caH: ca.getBoundingClientRect().height };
                                cg.style.alignItems = '';
                                at.style.flex = '';
                                return res;
                            }"""
                        )
                        self.assertLessEqual(heights["caH"], heights["csH"] + 1)
                finally:
                    ctx.close()

    def test_utc_timezone_keeps_kst_fmtmd_and_calendar_today(self):
        # Fix clock to 2026-12-15T16:00:00Z == 2026-12-16 01:00:00 KST.
        # Under UTC timezone, local date is Dec 15 while Asia/Seoul date is Dec 16.
        fixed_clock_js = """
            (() => {
              const FIXED = Date.parse('2026-12-15T16:00:00.000Z');
              const OrigDate = Date;
              class MockDate extends OrigDate {
                constructor(...args) {
                  if (args.length === 0) super(FIXED);
                  else super(...args);
                }
                static now() { return FIXED; }
              }
              window.Date = MockDate;
            })();
        """
        sample = self._make_dataset(
            [
                {
                    "id": "UtcKstVid01",
                    "title": "UTC 자정 전 KST 12월 16일 영상 #Shorts",
                    "published": "2026-12-15T15:30:00+00:00",  # 2026-12-16 00:30 KST
                    "url": "https://www.youtube.com/shorts/UtcKstVid01",
                },
                {
                    "id": "UtcKstVid02",
                    "title": "전일 영상 #Shorts",
                    "published": "2026-12-15T00:25:03+00:00",  # 2026-12-15 09:25 KST
                    "url": "https://www.youtube.com/shorts/UtcKstVid02",
                },
            ]
        )

        def mutate(root: Path):
            (root / "data" / "youtube.json").write_text(json.dumps(sample, ensure_ascii=False), encoding="utf-8")

        manifest = json.loads((ROOT / "data" / "archive" / "issues_manifest.json").read_text(encoding="utf-8"))
        latest_issue_date = manifest[-1]["issue_date"]  # e.g. "2026-12-19"
        latest_y, latest_m, latest_d = [int(x) for x in latest_issue_date.split("-")]
        latest_md = f"{latest_m:02d}.{latest_d:02d}"
        latest_ko = f"{latest_y}년 {latest_m}월 {latest_d}일"

        with _served_site_copy(mutate) as (base_url, _):
            # Compare UTC vs Asia/Seoul across home top, shorts, Market Snapshot, and Market Pulse
            kst_ctx, kst_page, kst_c, kst_e = self._open_page(
                base_url, "/", width=1280, timezone_id="Asia/Seoul", init_script=fixed_clock_js
            )
            try:
                self.assertEqual(kst_e, [])
                self.assertEqual(kst_c, [])
                kst_home_dates = {
                    "csFlagR": kst_page.locator("#csFlagR").text_content(),
                    "mastBadge": kst_page.locator("#mastMetaRow .status-badge").text_content(),
                    "mastDate": kst_page.locator("#mastMetaRow .mm-date").text_content(),
                    "metricsAsOf": kst_page.locator("#metricsAsOf").text_content(),
                    "tubeDates": kst_page.locator("#tubeGrid .tube-card-date").all_text_contents(),
                    "tubeBadge": kst_page.locator("#tubeDateBadge").text_content(),
                    "pulseDates": kst_page.locator("#pulseGrid .pulse-date").all_text_contents(),
                    "dailyFirst": kst_page.locator("#dailyRecent li .date").first.text_content(),
                }
            finally:
                kst_ctx.close()

            ctx, page, console_errs, page_errs = self._open_page(
                base_url, "/", width=1280, timezone_id="UTC", init_script=fixed_clock_js
            )
            try:
                self.assertEqual(page_errs, [])
                self.assertEqual(console_errs, [])
                utc_home_dates = {
                    "csFlagR": page.locator("#csFlagR").text_content(),
                    "mastBadge": page.locator("#mastMetaRow .status-badge").text_content(),
                    "mastDate": page.locator("#mastMetaRow .mm-date").text_content(),
                    "metricsAsOf": page.locator("#metricsAsOf").text_content(),
                    "tubeDates": page.locator("#tubeGrid .tube-card-date").all_text_contents(),
                    "tubeBadge": page.locator("#tubeDateBadge").text_content(),
                    "pulseDates": page.locator("#pulseGrid .pulse-date").all_text_contents(),
                    "dailyFirst": page.locator("#dailyRecent li .date").first.text_content(),
                }
                self.assertEqual(utc_home_dates, kst_home_dates)
                # Latest edition date must render in Asia/Seoul even in UTC browser (no -1 day shift)
                self.assertIn(latest_md, utc_home_dates["csFlagR"])
                self.assertIn(latest_md, utc_home_dates["mastBadge"])
                self.assertIn(latest_ko, utc_home_dates["mastDate"])
                self.assertEqual(utc_home_dates["dailyFirst"], latest_md)
                self.assertTrue(len(utc_home_dates["pulseDates"]) > 0)
                # Shorts card date & NEW badge follow Asia/Seoul (12.16 == today KST)
                self.assertEqual(utc_home_dates["tubeDates"], ["12.16", "12.15"])
                self.assertEqual(page.locator("#tubeGrid .tube-badge").all_text_contents(), ["NEW"])
                # Home mini calendar marks day 16 as '오늘' (not UTC's day 15)
                self.assertEqual(page.locator("#calDays .cd-today").get_attribute("data-day"), "16")
                self.assertEqual(page.locator("#calDays .cd-today .cd-today-mark").text_content(), "오늘")
            finally:
                ctx.close()

            # /calendar/ page also highlights day 16 under UTC timezone
            cal_ctx, cal_page, cal_console, cal_errs = self._open_page(
                base_url, "/calendar/", width=1280, timezone_id="UTC", init_script=fixed_clock_js
            )
            try:
                self.assertEqual(cal_errs, [])
                self.assertEqual(cal_console, [])
                self.assertEqual(cal_page.locator("#bcDays .bcd-today .bcd-n").text_content(), "16")
            finally:
                cal_ctx.close()

            # /markets.html dates (fmtMD in .tc-period-flow & #termRangeDates) must match identically between UTC and Asia/Seoul
            mkt_kst_ctx, mkt_kst_page, mk_c, mk_e = self._open_page(
                base_url, "/markets.html", width=1280, timezone_id="Asia/Seoul", init_script=fixed_clock_js
            )
            try:
                self.assertEqual(mk_e, [])
                self.assertEqual(mk_c, [])
                kst_range = mkt_kst_page.locator("#termRangeDates").text_content()
                kst_flows = mkt_kst_page.locator(".tc-period-flow").all_text_contents()
            finally:
                mkt_kst_ctx.close()

            mkt_utc_ctx, mkt_utc_page, mu_c, mu_e = self._open_page(
                base_url, "/markets.html", width=1280, timezone_id="UTC", init_script=fixed_clock_js
            )
            try:
                self.assertEqual(mu_e, [])
                self.assertEqual(mu_c, [])
                utc_range = mkt_utc_page.locator("#termRangeDates").text_content()
                utc_flows = mkt_utc_page.locator(".tc-period-flow").all_text_contents()
                self.assertTrue(len(kst_flows) > 0, "expected .tc-period-flow entries on /markets.html")
                self.assertEqual(utc_range, kst_range)
                self.assertEqual(utc_flows, kst_flows)
            finally:
                mkt_utc_ctx.close()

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
                ctx, page, console_errs, page_errs = self._open_page(base_url, "/", width=1280)
                try:
                    self.assertEqual(page_errs, [], f"{name} page errors: {page_errs}")
                    if name != "missing":
                        self.assertEqual(console_errs, [], f"{name} console errors: {console_errs}")
                    self.assertEqual(page.locator("iframe").count(), 0)
                    self.assertEqual(page.locator("#tubeGrid .tube-channel-card").count(), 1)
                    self.assertEqual(page.locator("#tubeGrid .tube-stage").count(), 0)
                finally:
                    ctx.close()

    def test_summary_only_and_date_heading_and_archive_play_links(self):
        yesterday_kst = (dt.datetime.now(uy.KST) - dt.timedelta(days=1)).strftime("%Y-%m-%d")
        manifest = json.loads((ROOT / "data" / "archive" / "issues_manifest.json").read_text(encoding="utf-8"))
        recent_issue_date = manifest[-1]["issue_date"]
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
                recent_issue_date: {
                    "summary": {
                        "id": "ZnC57dPjf9U",
                        "title": f"[요약] {recent_issue_date} 발행판 쇼츠",
                        "published": f"{yesterday_kst}T09:05:00+09:00",
                        "url": "https://www.youtube.com/shorts/ZnC57dPjf9U",
                    },
                    "ai": None,
                }
            },
        }

        def mutate(root: Path):
            (root / "data" / "youtube.json").write_text(json.dumps(sample, ensure_ascii=False), encoding="utf-8")

        with _served_site_copy(mutate) as (base_url, _):
            # Homepage check (same id in latest & history -> deduped to 1 video + 1 channel card, no NEW badge since yesterday)
            ctx, page, console_errs, page_errs = self._open_page(base_url, "/", width=390)
            try:
                self.assertEqual(page_errs, [])
                self.assertEqual(console_errs, [])
                self.assertEqual(page.locator("#tubeHeading").text_content(), "MOO:TUBE · 최신 쇼츠")
                self.assertEqual(page.locator("#tubeGrid .tube-stage").count(), 1)
                self.assertEqual(page.locator("#tubeGrid .tube-channel-card").count(), 1)
                self.assertEqual(page.locator("#tubeGrid .tube-badge").count(), 0)
                # The Archive (#dailyRecent) has ▶ link for 2026-12-12
                arch_link = page.locator("#dailyRecent a.rc-tube-link").first
                self.assertEqual(arch_link.text_content(), "▶")
                self.assertEqual(arch_link.get_attribute("href"), "https://www.youtube.com/shorts/ZnC57dPjf9U")
            finally:
                ctx.close()

            # /archive/ page check (also verifies #42 retired MOO:Q link preserved)
            arch_ctx, arch_page, a_console, a_page_errs = self._open_page(base_url, "/archive/", width=1280)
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
                arch_ctx.close()

    def test_archive_play_link_skips_unplayable_and_hides_when_only_404(self):
        manifest = json.loads((ROOT / "data" / "archive" / "issues_manifest.json").read_text(encoding="utf-8"))
        d1 = manifest[-1]["issue_date"]  # newest issue: ONLY playable:false video -> no ▶
        d2 = manifest[-2]["issue_date"]  # second newest: playable:false first + playable second -> ▶ links to playable
        sample = {
            "channel_id": "UCPq0u3k3-RVftkwA-UaE-Aw",
            "channel_url": "https://www.youtube.com/@mooconomy",
            "latest": {"summary": None, "ai": None},
            "history": {
                d1: {
                    "summary": None,
                    "ai": None,
                    "other": [
                        {
                            "id": "DeadOnly001",
                            "title": "삭제된 쇼츠만 있는 날 #Shorts",
                            "published": f"{d1}T09:00:00+09:00",
                            "url": "https://www.youtube.com/shorts/DeadOnly001",
                            "playable": False,
                        }
                    ],
                },
                d2: {
                    "summary": None,
                    "ai": None,
                    "other": [
                        {
                            "id": "DeadFirst02",
                            "title": "삭제된 1번 쇼츠 #Shorts",
                            "published": f"{d2}T09:10:00+09:00",
                            "url": "https://www.youtube.com/shorts/DeadFirst02",
                            "playable": False,
                        },
                        {
                            "id": "LiveBack002",
                            "title": "정상 2번 쇼츠 #Shorts",
                            "published": f"{d2}T09:05:00+09:00",
                            "url": "https://www.youtube.com/shorts/LiveBack002",
                        },
                    ],
                },
            },
        }

        def mutate(root: Path):
            (root / "data" / "youtube.json").write_text(json.dumps(sample, ensure_ascii=False), encoding="utf-8")

        with _served_site_copy(mutate) as (base_url, _):
            # Home #dailyRecent check
            h_ctx, h_page, h_c, h_e = self._open_page(base_url, "/", width=1280)
            try:
                self.assertEqual(h_e, [])
                self.assertEqual(h_c, [])
                daily_links = h_page.locator("#dailyRecent a.rc-tube-link")
                self.assertEqual(daily_links.count(), 1)
                self.assertEqual(daily_links.first.get_attribute("href"), "https://www.youtube.com/shorts/LiveBack002")
            finally:
                h_ctx.close()

            # /archive/ timeline check (app.js:81-83)
            a_ctx, a_page, a_c, a_e = self._open_page(base_url, "/archive/", width=1280)
            try:
                self.assertEqual(a_e, [])
                self.assertEqual(a_c, [])
                # d1 has ONLY playable:false -> zero ▶ link on d1 card
                d1_item = a_page.locator(f".timeline .tl-item:has(a.tl-card[href*='/issues/{d1}.html'])")
                self.assertEqual(d1_item.count(), 1)
                self.assertEqual(d1_item.locator(".tl-tube-link").count(), 0)
                # d2 has playable:false + playable -> ▶ link points to LiveBack002
                d2_item = a_page.locator(f".timeline .tl-item:has(a.tl-card[href*='/issues/{d2}.html'])")
                self.assertEqual(d2_item.count(), 1)
                self.assertEqual(d2_item.locator(".tl-tube-link").count(), 1)
                self.assertEqual(
                    d2_item.locator(".tl-tube-link").first.get_attribute("href"),
                    "https://www.youtube.com/shorts/LiveBack002",
                )
                self.assertEqual(a_page.locator(".timeline .tl-tube-link").count(), 1)
            finally:
                a_ctx.close()

    def test_unprefixed_three_shorts_fills_fourth_slot_with_channel_card_and_no_new_badge(self):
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
            ctx, page, console_errs, page_errs = self._open_page(base_url, "/", width=1280)
            try:
                self.assertEqual(page_errs, [])
                self.assertEqual(console_errs, [])
                self.assertEqual(page.locator("#tubeHeading").text_content(), "MOO:TUBE · 최신 쇼츠")
                self.assertEqual(page.locator("iframe").count(), 0)
                self.assertEqual(page.locator("#tubeGrid .tube-card").count(), 3)
                self.assertEqual(page.locator("#tubeGrid .tube-channel-card").count(), 1)
                self.assertEqual(page.locator("#tubeGrid .tube-badge").count(), 0)
                self.assertEqual(page.locator("#tubeGrid .tube-card-date").all_text_contents(), ["12.13", "12.13", "12.11"])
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
                ctx.close()

    def test_instagram_link_hidden_when_handle_empty(self):
        def mutate(root: Path):
            js_path = root / "home-data.js"
            src = js_path.read_text(encoding="utf-8")
            updated = src.replace("var INSTAGRAM_HANDLE = 'mooconomy';", "var INSTAGRAM_HANDLE = '';", 1)
            self.assertNotEqual(src, updated, "INSTAGRAM_HANDLE constant not found in home-data.js")
            js_path.write_text(updated, encoding="utf-8")

        with _served_site_copy(mutate) as (base_url, _):
            ctx, page, console_errs, page_errs = self._open_page(base_url, "/", width=1280)
            try:
                self.assertEqual(page_errs, [])
                self.assertEqual(console_errs, [])
                self.assertEqual(page.locator('#tube a[href*="instagram.com"]').count(), 0)
                self.assertEqual(page.locator("#tubeInsta").count(), 0)
                self.assertEqual(page.locator("#tubeMore").count(), 1)
            finally:
                ctx.close()


if __name__ == "__main__":
    unittest.main()
