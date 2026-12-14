import json
import re
import tempfile
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs, parse_qsl, urlencode, urlsplit, urlunsplit


class InputError(ValueError):
    """Invalid research data or configuration."""


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write_text(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = tempfile.NamedTemporaryFile(dir=path.parent, delete=False, mode="w", encoding="utf-8")
    temp_path = Path(temp.name)
    try:
        with temp:
            temp.write(text)
        temp_path.replace(path)
    finally:
        temp_path.unlink(missing_ok=True)


def write_json(path, value):
    write_text(path, json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n")


def utc_now():
    return datetime.now(timezone.utc)


def day(value, label):
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise InputError(f"{label} must be YYYY-MM-DD")
    try:
        return date.fromisoformat(value)
    except ValueError as error:
        raise InputError(f"{label}: {error}") from error


def canonical_url(value):
    if not isinstance(value, str) or any(char.isspace() or char in "<>\\" for char in value):
        raise InputError("Expected a public HTTP(S) URL")
    try:
        parts = urlsplit(value)
        if parts.scheme not in {"https", "http"} or not parts.hostname or parts.username is not None:
            raise InputError("Expected a public HTTP(S) URL")
    except ValueError as error:
        raise InputError("Expected a public HTTP(S) URL") from error
    hostname = parts.hostname.lower().removeprefix("www.")
    if hostname in {"youtube.com", "youtu.be", "m.youtube.com"}:
        query = parse_qs(parts.query)
        segments = parts.path.strip("/").split("/")
        video_id = query.get("v", [""])[0]
        if hostname == "youtu.be" or (len(segments) == 2 and segments[0] in {"live", "shorts", "embed"}):
            video_id = segments[-1]
        if re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id) and (
            hostname == "youtu.be" or parts.path == "/watch" or segments[0] in {"live", "shorts", "embed"}
        ):
            return f"https://www.youtube.com/watch?v={video_id}"
    if hostname in {"twitter.com", "x.com", "mobile.twitter.com"}:
        match = re.search(r"/status(?:es)?/(\d+)(?:/|$)", parts.path)
        if match:
            return f"https://x.com/i/status/{match[1]}"
    kept = [(key, item) for key, item in parse_qsl(parts.query, keep_blank_values=True)
            if not key.lower().startswith("utm_") and key.lower() not in {"fbclid", "gclid"}]
    return urlunsplit((parts.scheme, parts.netloc.lower(), parts.path or "/", urlencode(kept), ""))
