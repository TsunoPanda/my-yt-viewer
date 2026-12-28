import json
import re
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path

CHANNELS_FILE = Path("channels.txt")
OUTPUT_FILE = Path("public/videos.json")
MAX_PER_CHANNEL = 15
TIMEOUT_SEC = 15
RETRIES = 2

ATOM_NS = {
    "atom": "http://www.w3.org/2005/Atom",
    "yt": "http://www.youtube.com/xml/schemas/2015",
}
VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
JST = timezone(timedelta(hours=9))


def load_channel_ids() -> list[str]:
    if not CHANNELS_FILE.exists():
        return []
    ids: list[str] = []
    seen: set[str] = set()
    for raw_line in CHANNELS_FILE.read_text(encoding="utf-8").splitlines():
        cid = raw_line.split("#", 1)[0].strip()
        if cid and cid not in seen:
            seen.add(cid)
            ids.append(cid)
    return ids


def build_feed_url(channel_id: str) -> str:
    # UCで始まるIDをUULFに置換すると、ショート動画等を除外した通常動画フィードになる
    if channel_id.startswith("UC") and len(channel_id) == 24:
        playlist_id = "UULF" + channel_id[2:]
        return f"https://www.youtube.com/feeds/videos.xml?playlist_id={playlist_id}"
    return f"https://www.youtube.com/feeds/videos.xml?channel_id={channel_id}"


def load_previous_cache(allowed_ids: set[str]) -> dict[str, list[dict]]:
    cache: dict[str, list[dict]] = {}
    if not OUTPUT_FILE.exists():
        return cache
    try:
        data = json.loads(OUTPUT_FILE.read_text(encoding="utf-8"))
        for v in data.get("videos", []):
            cid = v.get("channel_id")
            if cid in allowed_ids:
                cache.setdefault(cid, []).append(v)
    except (json.JSONDecodeError, OSError):
        pass
    return cache


def fetch_xml(url: str) -> bytes | None:
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "Mozilla/5.0 (compatible; PersonalYTViewer/1.0)"},
    )
    for attempt in range(RETRIES + 1):
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT_SEC) as resp:
                return resp.read()
        except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError) as e:
            print(f"[WARN] attempt {attempt + 1} failed for {url}: {e}")
            if attempt < RETRIES:
                time.sleep(2 * (attempt + 1))
    return None


def parse_feed(xml_bytes: bytes, channel_id: str) -> list[dict]:
    root = ET.fromstring(xml_bytes)
    feed_title = root.findtext("atom:title", default="Unknown", namespaces=ATOM_NS).strip()
    videos: list[dict] = []
    for entry in root.findall("atom:entry", ATOM_NS)[:MAX_PER_CHANNEL]:
        vid = entry.findtext("yt:videoId", default="", namespaces=ATOM_NS).strip()
        title = entry.findtext("atom:title", default="", namespaces=ATOM_NS).strip()
        published = entry.findtext("atom:published", default="", namespaces=ATOM_NS).strip()
        author = entry.findtext(
            "atom:author/atom:name", default=feed_title, namespaces=ATOM_NS
        ).strip()
        if vid and VIDEO_ID_RE.match(vid):
            videos.append(
                {
                    "id": vid,
                    "title": title,
                    "channel": author,
                    "channel_id": channel_id,
                    "published": published,
                }
            )
    return videos


def main() -> None:
    channel_ids = load_channel_ids()
    prev_cache = load_previous_cache(set(channel_ids))
    all_videos: list[dict] = []

    for cid in channel_ids:
        url = build_feed_url(cid)
        xml_bytes = fetch_xml(url)
        if xml_bytes is not None:
            try:
                parsed = parse_feed(xml_bytes, cid)
                all_videos.extend(parsed)
                print(f"[OK] {cid}: {len(parsed)} videos")
            except ET.ParseError as e:
                print(f"[WARN] XML parse error for {cid}: {e}")
                all_videos.extend(prev_cache.get(cid, []))
        else:
            # 一時的な404/エラー時は前回キャッシュを維持して一覧消失を防ぐ
            cached = prev_cache.get(cid, [])
            print(f"[FALLBACK] {cid}: using {len(cached)} cached videos")
            all_videos.extend(cached)
        time.sleep(1)

    all_videos.sort(key=lambda v: v.get("published", ""), reverse=True)
    now_jst = datetime.now(JST).strftime("%Y-%m-%d %H:%M JST")

    OUTPUT_FILE.parent.mkdir(parents=True, exist_ok=True)
    payload = {"updated_at": now_jst, "videos": all_videos}
    OUTPUT_FILE.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"[DONE] wrote {len(all_videos)} videos to {OUTPUT_FILE}")


if __name__ == "__main__":
    main()