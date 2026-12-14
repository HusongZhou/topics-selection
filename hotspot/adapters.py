import json
import os
import re
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from xml.etree import ElementTree

from .common import InputError, canonical_url, read_json, utc_now, write_json


HN_ITEMS = "https://hacker-news.firebaseio.com/v0/item/"
YOUTUBE_API = "https://www.googleapis.com/youtube/v3/"


class FetchError(RuntimeError):
    pass


class Client:
    def __init__(self, run):
        self.limit = run["network_requests"]
        self.deadline = time.monotonic() + run["network_seconds"]
        self.requests = 0

    def get(self, url, headers=None):
        request = Request(url, headers={"User-Agent": "HotspotDiscovery/1.0", **(headers or {})})
        for attempt in range(2):
            remaining = self.deadline - time.monotonic()
            if self.requests >= self.limit or remaining <= 0:
                raise FetchError("request or time budget exhausted")
            self.requests += 1
            try:
                with urlopen(request, timeout=min(4, remaining)) as response:
                    body = response.read(2_000_001)
                    if len(body) > 2_000_000:
                        raise FetchError("response too large")
                    return body
            except HTTPError as error:
                delay = error.headers.get("Retry-After", "")
                retryable = error.code in {429, 500, 502, 503, 504}
                if delay.isdecimal():
                    wait = int(delay)
                elif delay:
                    # Defer server-directed HTTP-date waits to a later collection.
                    wait = remaining
                else:
                    wait = remaining if error.code == 429 else 0.25
                if not retryable or attempt or wait > 2 or wait >= remaining:
                    raise FetchError(f"HTTP {error.code}") from None
                time.sleep(wait)
            except (URLError, TimeoutError, OSError) as error:
                # Avoid recording a URL containing an API token or request headers.
                reason = getattr(error, "reason", error)
                raise FetchError(f"network unavailable ({type(reason).__name__})") from None
        raise FetchError("request failed")

    def json(self, url, headers=None):
        try:
            return json.loads(self.get(url, headers))
        except (UnicodeError, json.JSONDecodeError):
            raise FetchError("invalid JSON response") from None


def publication(value):
    if not value:
        return None
    try:
        if isinstance(value, (int, float)):
            return datetime.fromtimestamp(value, timezone.utc).isoformat()
        try:
            result = datetime.fromisoformat(value)
        except ValueError:
            result = parsedate_to_datetime(value)
        return result.isoformat()
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def feed_items(body, limit):
    root = ElementTree.fromstring(body)
    entries = root.findall("./channel/item") or root.findall("./{*}entry")
    if not entries and root.tag.rsplit("}", 1)[-1] not in {"rss", "feed"}:
        raise FetchError("expected RSS or Atom")
    signals = []
    for entry in entries[:limit]:
        title = entry.findtext("{*}title")
        links = [link.get("href") or link.text for link in entry.findall("{*}link")
                 if link.get("rel", "alternate") == "alternate"]
        url = next((link for link in links if link and link.startswith(("https://", "http://"))), None)
        if title and url:
            signals.append({"title": title.strip(), "url": url,
                            "published_at": publication(entry.findtext("{*}pubDate") or entry.findtext("{*}published") or entry.findtext("{*}updated")),
                            "metric": entry.findtext("{*}approx_traffic")})
    return signals


def get_entries(client, provider):
    url, limit, kind = provider["url"], provider["limit"], provider["kind"]
    if kind == "feed":
        return feed_items(client.get(url), limit)
    if kind == "hn":
        ids = client.json(url)
        if not isinstance(ids, list):
            raise FetchError("expected an HN ID list")
        signals = []
        for item_id in ids[:limit]:
            if type(item_id) is not int:
                continue
            try:
                item = client.json(f"{HN_ITEMS}{item_id}.json")
            except FetchError:
                if signals:
                    return signals
                raise
            if item and item.get("title") and not (item.get("deleted") or item.get("dead")):
                thread = f"https://news.ycombinator.com/item?id={item_id}"
                signals.append({"title": item["title"], "url": item.get("url") or thread, "thread": thread,
                                "published_at": publication(item.get("time")), "metric": item.get("score")})
        return signals
    if kind == "zhihu":
        payload = client.json(url, {"Authorization": f"Bearer {os.environ['ZHIHU_ACCESS_SECRET']}"})
        items = payload.get("data")
        if isinstance(items, dict):
            items = items.get("list") or items.get("items") or items.get("data")
        if not isinstance(items, list):
            raise FetchError("unrecognized Zhihu response")
        signals = []
        for rank, record in enumerate(items[:limit], 1):
            item = record.get("target", record)
            link = item.get("url") or item.get("link") or record.get("url")
            if item.get("title") and link:
                signals.append({"title": item["title"], "url": link, "published_at": None,
                                "metric": {"rank": rank}})
        return signals
    raise InputError(f"Unknown provider kind: {kind}")


def collect(config, cache_directory):
    client = Client(config["run"])
    now = utc_now()
    providers = []
    by_url = {}
    for provider in config["sources"]:
        provider_id = provider["id"]
        if not re.fullmatch(r"[a-z0-9-]+", provider_id):
            raise InputError(f"Invalid provider ID: {provider_id}")
        path = cache_directory / f"{provider_id}.json"
        state = {"id": provider_id, "status": "missing_key", "count": 0, "requests": 0}
        if not provider.get("enabled", True):
            providers.append({**state, "status": "disabled"})
            continue
        if provider["kind"] == "zhihu" and not os.environ.get("ZHIHU_ACCESS_SECRET"):
            providers.append(state)
            continue
        cached = None
        age = None
        if path.is_file():
            try:
                record = read_json(path)
                if record["url"] == provider["url"]:
                    age = (now - datetime.fromisoformat(record["observed_at"])).total_seconds()
                    cached = record
            except (TypeError, ValueError, KeyError, OSError):
                pass
        before = client.requests
        observed_at = now.isoformat()
        if cached and 0 <= age <= provider["ttl_seconds"]:
            state["status"], entries, observed_at = "cached", cached["items"], cached["observed_at"]
        else:
            try:
                entries = get_entries(client, provider)
                state["status"] = "ok" if entries else "empty"
                if entries:
                    write_json(path, {"url": provider["url"], "observed_at": observed_at, "items": entries})
            except (FetchError, ElementTree.ParseError, AttributeError, TypeError) as error:
                state["status"] = "failed"
                state["detail"] = str(error) if isinstance(error, FetchError) else "invalid source payload"
                entries = []
                if cached and 0 <= age <= 86400:
                    state["status"], entries, observed_at = "stale", cached["items"], cached["observed_at"]
        state.update(count=len(entries), requests=client.requests - before)
        providers.append(state)
        for entry in entries:
            try:
                key = canonical_url(entry["url"])
            except InputError:
                continue
            signal = by_url.setdefault(key, {"url": key, "title": entry["title"], "observations": []})
            signal["observations"].append({**entry, "provider": provider_id, "region": provider["region"],
                                           "observed_at": observed_at, "stale": state["status"] == "stale"})
    return {"observed_at": now.isoformat(), "network_requests": client.requests,
            "providers": providers, "signals": list(by_url.values())}


def youtube_metadata(config, queries):
    key = os.environ.get("YOUTUBE_API_KEY")
    if not key:
        return {"status": "missing_key", "requests": 0, "videos": []}
    client = Client(config["run"])
    ids = {}
    errors = []
    for query in queries:
        params = urlencode({"key": key, "part": "snippet", "type": "video", "maxResults": 5, "q": query})
        try:
            data = client.json(f"{YOUTUBE_API}search?{params}")
            for item in data.get("items", []):
                video_id = item.get("id", {}).get("videoId")
                if video_id:
                    ids.setdefault(video_id, item)
        except FetchError as error:
            errors.append(str(error))
    videos = []
    if ids:
        params = urlencode({"key": key, "part": "snippet,contentDetails,status", "id": ",".join(list(ids)[:50])})
        try:
            videos = client.json(f"{YOUTUBE_API}videos?{params}").get("items", [])
        except FetchError as error:
            errors.append(str(error))
    return {"status": "partial" if errors else "ok", "requests": client.requests,
            "errors": errors, "videos": videos, "matched_ids": list(ids)}
