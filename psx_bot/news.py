"""Business / economy headlines from Pakistani news RSS feeds."""
import datetime as dt
import html
import re
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime

import requests

FEEDS = {
    "Dawn Business": "https://www.dawn.com/feeds/business",
    "Tribune Business": "https://tribune.com.pk/feed/business",
    "Business Recorder": "https://www.brecorder.com/feeds/latest-news",
}
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) psx-assistant"}


def _clean(text):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html.unescape(text or ""))).strip()


def headlines(hours=36, limit=60):
    cutoff = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=hours)
    items, seen = [], set()
    for source, url in FEEDS.items():
        try:
            r = requests.get(url, headers=HEADERS, timeout=40)
            root = ET.fromstring(r.content)
        except Exception as e:
            print(f"  news: {source} failed ({e})")
            continue
        for it in root.iter("item"):
            title = _clean(it.findtext("title"))
            if not title or title.lower() in seen:
                continue
            try:
                when = parsedate_to_datetime(it.findtext("pubDate"))
            except Exception:
                when = None
            if when and when < cutoff:
                continue
            seen.add(title.lower())
            items.append({
                "source": source,
                "title": title,
                "summary": _clean(it.findtext("description"))[:240],
                "time": when.isoformat() if when else None,
                "link": it.findtext("link"),
            })
    items.sort(key=lambda x: x["time"] or "", reverse=True)
    return items[:limit]
