"""YouTube Shorts RSS -> data/youtube.json updater.

Fetches the @mooconomy Shorts playlist RSS (UUSH) first, falling back to the
channel RSS if UUSH fails or yields zero entries. Never overwrites the output
file when fetching fails or returns 0 valid entries. Deterministic output (no
volatile timestamps) so git diff is non-empty only when video data changes.
"""
from __future__ import annotations

import argparse
import copy
import datetime as dt
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Callable

CHANNEL_ID = "UCPq0u3k3-RVftkwA-UaE-Aw"
CHANNEL_URL = "https://www.youtube.com/@mooconomy"
UUSH_PLAYLIST_ID = "UUSH" + CHANNEL_ID[2:]
SHORTS_RSS_URL = f"https://www.youtube.com/feeds/videos.xml?playlist_id={UUSH_PLAYLIST_ID}"
CHANNEL_RSS_URL = f"https://www.youtube.com/feeds/videos.xml?channel_id={CHANNEL_ID}"
OEMBED_URL_TMPL = "https://www.youtube.com/oembed?url=https://www.youtube.com/watch?v={vid}&format=json"
HISTORY_RECHECK_LIMIT = 30
OEMBED_TIMEOUT = 10
OEMBED_DELAY_SEC = 0.05

KST = dt.timezone(dt.timedelta(hours=9))
VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{6,20}$")
ATOM_NS = "http://www.w3.org/2005/Atom"
YT_NS = "http://www.youtube.com/xml/schemas/2015"
NS = {"atom": ATOM_NS, "yt": YT_NS}

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OUTPUT = ROOT / "data" / "youtube.json"


def _parse_iso_dt(value: str) -> dt.datetime:
    raw = (value or "").strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    parsed = dt.datetime.fromisoformat(raw)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.timezone.utc)
    return parsed


def to_kst_date(published_iso: str) -> str:
    return _parse_iso_dt(published_iso).astimezone(KST).strftime("%Y-%m-%d")


def classify_title(title: str) -> str:
    stripped = (title or "").lstrip()
    if stripped.startswith("[요약]"):
        return "summary"
    if stripped.upper().startswith("[AI]"):
        return "ai"
    return "other"


def parse_feed_xml(xml_text: str) -> list[dict]:
    root = ET.fromstring(xml_text)
    items_by_id: dict[str, dict] = {}
    for entry in root.findall("atom:entry", NS):
        vid = (entry.findtext("yt:videoId", default="", namespaces=NS) or "").strip()
        title = (entry.findtext("atom:title", default="", namespaces=NS) or "").strip()
        published = (entry.findtext("atom:published", default="", namespaces=NS) or "").strip()
        if not vid or not VIDEO_ID_RE.match(vid) or not title or not published:
            continue
        try:
            _parse_iso_dt(published)
        except ValueError:
            continue

        url = ""
        for link in entry.findall("atom:link", NS):
            if link.attrib.get("rel", "alternate") == "alternate" and link.attrib.get("href"):
                url = link.attrib["href"].strip()
                break
        if not url:
            url = f"https://www.youtube.com/shorts/{vid}"

        items_by_id[vid] = {
            "id": vid,
            "title": title,
            "published": published,
            "url": url,
        }

    items = list(items_by_id.values())
    items.sort(key=lambda it: (_parse_iso_dt(it["published"]), it["id"]), reverse=True)
    return items


def _default_fetch(url: str, timeout: int = 15) -> str:
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "mooconomy-web-youtube-updater/1.0"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        status = getattr(resp, "status", 200)
        if status != 200:
            raise urllib.error.HTTPError(url, status, f"HTTP {status}", resp.headers, None)
        return resp.read().decode("utf-8")


def fetch_rss_entries(
    timeout: int = 15,
    fetcher: Callable[[str, int], str] | None = None,
) -> tuple[list[dict], str]:
    """Fetch Shorts RSS (UUSH) first; fall back to channel RSS on failure/0 entries."""
    do_fetch = fetcher or _default_fetch
    errors: list[str] = []
    for source_name, url in (("uush", SHORTS_RSS_URL), ("channel", CHANNEL_RSS_URL)):
        try:
            xml_text = do_fetch(url, timeout)
            entries = parse_feed_xml(xml_text)
            if entries:
                return entries, source_name
            errors.append(f"{source_name}: 0 valid entries")
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{source_name}: {exc}")
    raise RuntimeError("Failed to fetch YouTube RSS entries (" + "; ".join(errors) + ")")


def check_video_playable(
    video_id: str,
    timeout: int = 10,
    fetcher: Callable[[str, int], str] | None = None,
) -> bool:
    """Return False ONLY on explicit oEmbed HTTP 404 (deleted/private); keep playable on 200 or non-404/network errors."""
    if not video_id or not VIDEO_ID_RE.match(video_id):
        return False
    url = OEMBED_URL_TMPL.format(vid=video_id)
    do_fetch = fetcher or _default_fetch
    try:
        do_fetch(url, timeout)
        return True
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return False
        return True
    except Exception:  # noqa: BLE001
        return True


def annotate_playability(
    entries: list[dict],
    timeout: int = OEMBED_TIMEOUT,
    oembed_checker: Callable[[str, int], bool] | None = None,
    delay: float | None = None,
) -> list[dict]:
    """Check oEmbed for each RSS entry and mark HTTP 404 entries with playable=False (normal entries stay minimal)."""
    checker = oembed_checker or check_video_playable
    pace = OEMBED_DELAY_SEC if (delay is None and oembed_checker is None) else (delay or 0.0)
    out: list[dict] = []
    for idx, raw in enumerate(entries):
        item = copy.deepcopy(raw)
        vid = str(item.get("id") or "").strip()
        if vid and VIDEO_ID_RE.match(vid):
            if idx > 0 and pace > 0:
                time.sleep(pace)
            if not checker(vid, timeout):
                item["playable"] = False
            else:
                item.pop("playable", None)
        out.append(item)
    return out


def _derive_latest(sorted_history: dict[str, dict]) -> dict[str, dict | None]:
    latest_summary = None
    latest_ai = None
    for bucket in sorted_history.values():
        if bucket.get("summary") and bucket["summary"].get("playable") is not False:
            if latest_summary is None or _parse_iso_dt(bucket["summary"]["published"]) > _parse_iso_dt(latest_summary["published"]):
                latest_summary = copy.deepcopy(bucket["summary"])
        if bucket.get("ai") and bucket["ai"].get("playable") is not False:
            if latest_ai is None or _parse_iso_dt(bucket["ai"]["published"]) > _parse_iso_dt(latest_ai["published"]):
                latest_ai = copy.deepcopy(bucket["ai"])
    return {"summary": latest_summary, "ai": latest_ai}


def recheck_history_playability(
    dataset: dict,
    checked_ids: set[str] | None = None,
    limit: int = HISTORY_RECHECK_LIMIT,
    timeout: int = OEMBED_TIMEOUT,
    oembed_checker: Callable[[str, int], bool] | None = None,
    delay: float | None = None,
) -> dict:
    """Re-check up to `limit` newest unchecked playable items in history via oEmbed; mark 404 as playable=False."""
    if not isinstance(dataset, dict) or not isinstance(dataset.get("history"), dict) or limit <= 0:
        return dataset
    checker = oembed_checker or check_video_playable
    pace = OEMBED_DELAY_SEC if (delay is None and oembed_checker is None) else (delay or 0.0)
    already = set(checked_ids or ())
    out = copy.deepcopy(dataset)
    candidates: list[dict] = []
    for bucket in out["history"].values():
        if not isinstance(bucket, dict):
            continue
        for key in ("summary", "ai"):
            it = bucket.get(key)
            if isinstance(it, dict) and it.get("id") and it["id"] not in already and it.get("playable") is not False:
                candidates.append(it)
        for it in bucket.get("other") or []:
            if isinstance(it, dict) and it.get("id") and it["id"] not in already and it.get("playable") is not False:
                candidates.append(it)

    candidates.sort(key=lambda it: (_parse_iso_dt(it["published"]), it["id"]), reverse=True)
    for idx, it in enumerate(candidates[:limit]):
        if idx > 0 and pace > 0:
            time.sleep(pace)
        if not checker(it["id"], timeout):
            it["playable"] = False

    out["latest"] = _derive_latest(out["history"])
    return out


def _clean_item(raw: dict) -> dict | None:
    if not isinstance(raw, dict):
        return None
    vid = str(raw.get("id") or "").strip()
    title = str(raw.get("title") or "").strip()
    published = str(raw.get("published") or "").strip()
    url = str(raw.get("url") or "").strip()
    if not vid or not VIDEO_ID_RE.match(vid) or not title or not published:
        return None
    try:
        _parse_iso_dt(published)
    except ValueError:
        return None
    if not url:
        url = f"https://www.youtube.com/shorts/{vid}"
    cleaned = {"id": vid, "title": title, "published": published, "url": url}
    if raw.get("playable") is False:
        cleaned["playable"] = False
    return cleaned


def merge_dataset(existing: dict | None, entries: list[dict]) -> dict:
    if not entries:
        raise ValueError("Cannot merge empty entries list")

    history: dict[str, dict] = {}
    seen_existing: set[str] = set()
    if isinstance(existing, dict) and isinstance(existing.get("history"), dict):
        for date_key in sorted(existing["history"].keys(), reverse=True):
            bucket = existing["history"][date_key]
            if not isinstance(date_key, str) or not re.match(r"^\d{4}-\d{2}-\d{2}$", date_key):
                continue
            if not isinstance(bucket, dict):
                continue
            summary_item = _clean_item(bucket.get("summary"))
            if summary_item and summary_item["id"] in seen_existing:
                summary_item = None
            elif summary_item:
                seen_existing.add(summary_item["id"])

            ai_item = _clean_item(bucket.get("ai"))
            if ai_item and ai_item["id"] in seen_existing:
                ai_item = None
            elif ai_item:
                seen_existing.add(ai_item["id"])

            other_raw = bucket.get("other")
            other_items = []
            if isinstance(other_raw, list):
                for raw in other_raw:
                    cleaned = _clean_item(raw)
                    if cleaned and cleaned["id"] not in seen_existing:
                        seen_existing.add(cleaned["id"])
                        other_items.append(cleaned)
            history[date_key] = {
                "summary": summary_item,
                "ai": ai_item,
                "other": other_items,
            }

    sorted_entries = sorted(
        entries,
        key=lambda it: (_parse_iso_dt(it["published"]), it["id"]),
        reverse=True,
    )

    applied = 0
    for raw_entry in sorted_entries:
        item = _clean_item(raw_entry)
        if not item:
            continue
        applied += 1
        date_key = to_kst_date(item["published"])
        slot = classify_title(item["title"])

        # Remove any existing copy of the same video ID across all dates (e.g., retitled or date-shifted).
        for existing_bucket in history.values():
            if existing_bucket["summary"] and existing_bucket["summary"]["id"] == item["id"]:
                existing_bucket["summary"] = None
            if existing_bucket["ai"] and existing_bucket["ai"]["id"] == item["id"]:
                existing_bucket["ai"] = None
            if existing_bucket["other"]:
                existing_bucket["other"] = [o for o in existing_bucket["other"] if o["id"] != item["id"]]

        bucket = history.setdefault(date_key, {"summary": None, "ai": None, "other": []})

        if slot in ("summary", "ai"):
            cur = bucket[slot]
            if cur is None:
                bucket[slot] = copy.deepcopy(item)
            elif _parse_iso_dt(item["published"]) >= _parse_iso_dt(cur["published"]):
                bucket["other"].append(cur)
                bucket[slot] = copy.deepcopy(item)
            else:
                bucket["other"].append(copy.deepcopy(item))
        else:
            bucket["other"].append(copy.deepcopy(item))

    if applied == 0:
        raise ValueError("Cannot merge dataset with 0 valid entries")

    # Normalize & sort history (newest date first; omit empty "other" arrays).
    sorted_history: dict[str, dict] = {}
    for date_key in sorted(history.keys(), reverse=True):
        bucket = history[date_key]
        other_dedup: dict[str, dict] = {}
        for o in bucket["other"]:
            other_dedup[o["id"]] = o
        other_sorted = sorted(
            other_dedup.values(),
            key=lambda it: (_parse_iso_dt(it["published"]), it["id"]),
            reverse=True,
        )
        out_bucket: dict = {
            "summary": bucket["summary"],
            "ai": bucket["ai"],
        }
        if other_sorted:
            out_bucket["other"] = other_sorted
        if out_bucket["summary"] or out_bucket["ai"] or other_sorted:
            sorted_history[date_key] = out_bucket

    # Derive latest.summary and latest.ai strictly from playable classified slots.
    return {
        "channel_id": CHANNEL_ID,
        "channel_url": CHANNEL_URL,
        "latest": _derive_latest(sorted_history),
        "history": sorted_history,
    }


def load_existing(path: Path) -> dict | None:
    if not path.exists():
        return None
    with path.open("r", encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        raise ValueError(f"Existing output is not a JSON object: {path}")
    return data


def main(
    argv: list[str] | None = None,
    oembed_checker: Callable[[str, int], bool] | None = None,
) -> int:
    parser = argparse.ArgumentParser(description="Update data/youtube.json from YouTube RSS.")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT, help="Output JSON path")
    parser.add_argument("--rss-file", type=Path, default=None, help="Parse a local RSS XML file instead of fetching live")
    parser.add_argument("--check-oembed", action="store_true", help="Run oEmbed 404 check even with --rss-file")
    parser.add_argument("--fresh", action="store_true", help="Ignore existing output file when building dataset")
    parser.add_argument("--dry-run", action="store_true", help="Print resulting JSON without writing")
    args = parser.parse_args(argv)

    try:
        run_oembed = False
        if args.rss_file is not None:
            xml_text = args.rss_file.read_text(encoding="utf-8")
            entries = parse_feed_xml(xml_text)
            source = str(args.rss_file)
            if not entries:
                raise RuntimeError(f"0 valid entries in {args.rss_file}")
            run_oembed = bool(args.check_oembed or oembed_checker is not None)
        else:
            entries, source = fetch_rss_entries()
            run_oembed = True
        checked_ids: set[str] = set()
        if run_oembed:
            entries = annotate_playability(entries, timeout=OEMBED_TIMEOUT, oembed_checker=oembed_checker)
            checked_ids = {it["id"] for it in entries}
        existing = None if args.fresh else load_existing(args.output)
        dataset = merge_dataset(existing, entries)
        if run_oembed:
            dataset = recheck_history_playability(
                dataset,
                checked_ids=checked_ids,
                limit=HISTORY_RECHECK_LIMIT,
                timeout=OEMBED_TIMEOUT,
                oembed_checker=oembed_checker,
            )
    except Exception as exc:  # noqa: BLE001
        print(f"ERROR: {exc}; preserving existing {args.output}", file=sys.stderr)
        return 1

    rendered = json.dumps(dataset, ensure_ascii=False, indent=2) + "\n"

    if args.dry_run:
        sys.stdout.write(rendered)
        return 0

    if args.output.exists():
        current_text = args.output.read_text(encoding="utf-8").replace("\r\n", "\n")
        if current_text == rendered:
            print(f"unchanged {args.output} from {source} ({len(entries)} RSS entries)", file=sys.stderr)
            return 0

    args.output.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = args.output.with_suffix(args.output.suffix + ".tmp")
    tmp_path.write_text(rendered, encoding="utf-8", newline="\n")
    os.replace(tmp_path, args.output)
    print(f"updated {args.output} from {source} ({len(entries)} RSS entries)", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
