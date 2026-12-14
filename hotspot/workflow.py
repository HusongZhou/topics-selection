import re
from datetime import timedelta
from urllib.parse import urlsplit

from .common import InputError, canonical_url, day


EVIDENCE_ROLES = {"primary", "independent", "discussion", "trend", "sample", "youtube_api"}
PLATFORMS = {"youtube", "x", "official"}
REPLAY_BLOCKER = "历史回放，制作前需重新核实"
DIMENSIONS = {
    "timeliness": "热度与时效", "audience": "中文相关性", "information_gap": "信息差与新颖性",
    "standalone": "独立观看价值", "source_quality": "素材质量", "competition_and_effort": "竞争与制作成本",
}


def require(condition, message):
    if not condition:
        raise InputError(message)


def text(record, key):
    value = record.get(key)
    require(isinstance(value, str) and value.strip(), f"Missing text field: {key}")
    return value.strip()


def sequence(record, key):
    value = record.get(key)
    require(isinstance(value, list), f"Expected a list: {key}")
    return value


def strings(record, key):
    values = sequence(record, key)
    require(all(isinstance(value, str) and value.strip() for value in values), f"Expected string items: {key}")
    return values


def indexed(data, key):
    result = {}
    for record in sequence(data, key):
        require(isinstance(record, dict), f"Expected objects in {key}")
        record_id = text(record, "id")
        require(record_id not in result, f"Duplicate {key} ID: {record_id}")
        result[record_id] = record
    return result


def references(record, key, lookup):
    ids = strings(record, key)
    require(all(item in lookup for item in ids), f"Unknown reference in {key}: {ids}")
    return [lookup[item] for item in dict.fromkeys(ids)]


def date_field(record, key, cutoff):
    value = record.get(key)
    if value is not None:
        require(day(value, key) <= cutoff, f"{key} {value} is after report date {cutoff}")


def host(url):
    return urlsplit(url).hostname.removeprefix("www.")


def independent(first, second):
    return text(first, "origin").casefold() != text(second, "origin").casefold() and host(first["url"]) != host(second["url"])


def verify_event(event, evidence, cutoff, window_start):
    text(event, "title")
    text(event, "background")
    date_field(event, "occurred_on", cutoff)
    date_field(event, "reported_on", cutoff)
    impact = event.get("impact")
    require(impact in {"standard", "high"}, "impact must be standard or high")
    claims = sequence(event, "claims")
    require(bool(claims), "An event needs at least one key claim")
    references(event, "heat_evidence_ids", evidence)
    revival = references({"ids": event.get("revival_evidence_ids", [])}, "ids", evidence)
    date_basis = event.get("occurred_on") or event.get("reported_on")
    window_state = "unknown_date"
    if date_basis:
        window_state = "in_window" if day(date_basis, "event date") >= window_start else "outside"
    current_signals = []
    for item in revival:
        if item["role"] in {"sample", "youtube_api"}:
            continue
        signal_date = item.get("observed_on") if item["role"] == "trend" else item.get("published_on")
        if signal_date and day(signal_date, "revival date") >= window_start:
            current_signals.append(item["id"])
    if window_state == "outside" and current_signals:
        window_state = "resurfaced"
    checked = []
    for claim in claims:
        text(claim, "text")
        support = references(claim, "evidence_ids", evidence)
        primary = [item for item in support if item["role"] == "primary"]
        reporting = [item for item in support if item["role"] == "independent"]
        corroborated = any(independent(a, b) for a in primary for b in reporting)
        if impact == "standard":
            corroborated = bool(primary) or any(independent(a, b) for a in reporting for b in reporting)
        status = "conflict" if claim.get("conflict", False) else "verified" if corroborated else "insufficient"
        checked.append({**claim, "status": status})
    states = {claim["status"] for claim in checked}
    verification = "verified"
    if "conflict" in states:
        verification = "conflict"
    elif "insufficient" in states or (impact == "high" and not event.get("occurred_on")):
        verification = "insufficient"
    return {**event, "claims": checked, "verification": verification, "window_state": window_state,
            "revival_evidence_ids": current_signals}


def validate_source(source, evidence, cutoff, mode):
    for key in ("title", "publisher", "summary", "relationship"):
        text(source, key)
    url = canonical_url(text(source, "url"))
    platform = source.get("platform")
    require(platform in PLATFORMS, "Unknown video platform")
    if platform == "youtube":
        require(re.fullmatch(r"https://www\.youtube\.com/watch\?v=[A-Za-z0-9_-]{11}", url), "Expected a YouTube video URL")
    if platform == "x":
        require(re.fullmatch(r"https://x\.com/i/status/[0-9]+", url), "Expected an X post URL")
    date_field(source, "published_on", cutoff)
    if mode == "replay":
        require(source.get("published_on"), "Replay requires a source published_on date")
    duration = source.get("duration_seconds")
    if duration is not None:
        require(type(duration) is int and duration > 0, "Expected a positive integer for duration_seconds")
    require(source.get("rights") in {"confirmed", "pending", "denied"}, "Unknown rights state")
    require(source.get("captions") in {"available", "missing", "unknown"}, "Unknown caption state")
    require(source.get("access") in {"confirmed", "pending", "unavailable"}, "Unknown access state")
    support = references(source, "evidence_ids", evidence)
    if source["rights"] == "confirmed" or source["access"] == "confirmed":
        text(source, "rights_or_access_note")
        require(bool(support), "Confirmed rights or access must cite evidence")
    return {**source, "url": url}


def score_topic(topic, evidence, weights):
    ratings = topic.get("ratings", {})
    require(isinstance(ratings, dict) and ratings.keys() <= weights.keys(), "Unknown scoring dimension")
    supported = covered = 0
    breakdown = {}
    for key, weight in weights.items():
        rating = ratings.get(key)
        if rating is None:
            breakdown[key] = {"weight": weight, "level": None, "points": None}
            continue
        level = rating.get("level")
        require(type(level) is int and 0 <= level <= 2, f"{key}: level must be 0, 1 or 2")
        support = references(rating, "evidence_ids", evidence)
        require(support and all(item["role"] != "youtube_api" for item in support), f"{key}: independent scoring evidence required")
        points = weight * level / 2
        breakdown[key] = {**rating, "reason": text(rating, "reason"), "weight": weight, "points": points}
        supported += points
        covered += weight
    return {"points": supported, "coverage": covered, "breakdown": breakdown}


def evaluate_topic(topic, event, source, evidence, cutoff, mode):
    for key in ("title", "angle", "why_now", "next_action"):
        text(topic, key)
    require(1 <= len(strings(topic, "points")) <= 3, "A topic needs 1–3 core points")
    checks = sequence(topic, "search")
    require(len(checks) == len(PLATFORMS) and {item.get("platform") for item in checks} == PLATFORMS,
            "Record YouTube, X and official-site checks exactly once")
    for check in checks:
        require(check.get("state") in {"found", "not_found", "unavailable"}, "Invalid source search state")
        require(strings(check, "queries") or check["state"] == "unavailable", "Source search needs queries")
    if source:
        require(any(item["platform"] == source["platform"] and item["state"] == "found" for item in checks),
                "Selected source must match a successful platform search")
    competition = topic.get("competition", {})
    state = competition.get("state")
    require(state in {"sampled", "unknown"}, "Competition must be sampled or unknown")
    text(competition, "note")
    queries = strings(competition, "queries")
    samples = references(competition, "evidence_ids", evidence)
    date_field(competition, "observed_on", cutoff)
    if state == "sampled":
        count = competition.get("examined")
        require(type(count) is int and count > 0 and count >= len(samples) and queries and competition.get("observed_on"),
                "A sample needs query, date, and examined result count")
    minutes = topic.get("minutes")
    if minutes is not None:
        require(type(minutes) in {int, float} and 0 < minutes <= 300, "Invalid target minutes")
    clip = topic.get("clip")
    if clip is not None:
        start, end = clip.get("start_seconds"), clip.get("end_seconds")
        require(source and type(start) in {int, float} and type(end) in {int, float} and 0 <= start < end < 86400,
                "A clip needs valid start, end and source")
        if source.get("duration_seconds") is not None:
            require(end <= source["duration_seconds"], "Clip exceeds source duration")
        require(bool(references(clip, "evidence_ids", evidence)), "A clip needs timecode evidence")
    require(topic.get("format") in {"whole", "excerpt", "undecided"}, "Unknown format")

    reasons = []
    if mode == "replay":
        reasons.append(REPLAY_BLOCKER)
    if event["window_state"] == "outside":
        reasons.append("超出时间窗口")
    if event["window_state"] == "unknown_date":
        reasons.append("事件日期待核")
    if event["verification"] != "verified":
        reasons.append("待核事实")
    if source is None:
        reasons.append("待找素材")
    else:
        if source["rights"] != "confirmed":
            reasons.append("素材权利不可用" if source["rights"] == "denied" else "待核授权")
        if source["access"] != "confirmed":
            reasons.append("待核素材取得路径")
        if source["captions"] != "available":
            reasons.append("待字幕")
        if source["platform"] != "youtube":
            reasons.append("待本地文件接入")
        if topic["format"] == "undecided" or (topic["format"] == "excerpt" and clip is None):
            reasons.append("待核片段")
        if topic["format"] == "excerpt" and clip is not None:
            reasons.append("待片段生产适配")
    return {"status": reasons[0] if reasons else "可人工交接", "blockers": reasons, "ready_for_handoff": not reasons}


def pick_ranked(review, rank):
    """Read the published order without reranking a previous run or starting production."""
    order = review["top_ids"]
    require(type(rank) is int and 1 <= rank <= len(order),
            f"Requested rank {rank} is not in this shortlist ({len(order)} entries)")
    topic_id = order[rank - 1]
    matches = [topic for topic in review["topics"] if topic["id"] == topic_id]
    require(len(matches) == 1, f"Expected one topic for {topic_id}")
    topic = matches[0]
    event = review["events"][topic["event_id"]]
    source = review["sources"][topic["source_id"]] if topic.get("source_id") else None
    evidence = review["evidence"]
    claims = [{"text": claim["text"], "urls": [evidence[key]["url"] for key in claim["evidence_ids"]]}
              for claim in event["claims"] if claim["status"] == "verified"]
    blockers = list(topic["readiness"]["blockers"])
    # Older replay files predate the explicit replay blocker.
    if review["mode"] == "replay" and REPLAY_BLOCKER not in blockers:
        blockers.insert(0, REPLAY_BLOCKER)
    return {
        "as_of": review["as_of"], "mode": review["mode"], "rank": rank, "topic_id": topic_id,
        "title": topic["title"], "angle": topic["angle"], "format": topic["format"],
        "clip": topic.get("clip"), "source": source, "verified_claims": claims,
        "blockers": blockers, "next_action": topic["next_action"],
    }


def build_review(data, config):
    if not isinstance(data, dict):
        raise InputError("Research must be a JSON object")
    cutoff = day(data.get("as_of"), "as_of")
    lookback = config["run"].get("lookback_days", 5)
    require(type(lookback) is int and 1 <= lookback <= 365, "Invalid lookback_days")
    if data.get("window_start") is None:
        window_start = cutoff - timedelta(days=lookback - 1)
    else:
        window_start = day(data["window_start"], "window_start")
    require(window_start <= cutoff, "window_start must not follow as_of")
    mode = data.get("mode", "live")
    require(mode in {"live", "replay"}, "mode must be live or replay")
    weights = config["weights"]
    require(weights.keys() == DIMENSIONS.keys() and all(type(x) is int and x > 0 for x in weights.values())
            and sum(weights.values()) == 100, "Scoring weights must cover all dimensions and sum to 100")
    evidence = {key: dict(item) for key, item in indexed(data, "evidence").items()}
    for item in evidence.values():
        item["url"] = canonical_url(text(item, "url"))
        for key in ("title", "origin", "note"):
            text(item, key)
        require(item.get("role") in EVIDENCE_ROLES, "Unknown evidence role")
        date_field(item, "published_on", cutoff)
        date_field(item, "observed_on", cutoff)
        if mode == "replay":
            require(bool(item.get("published_on")) and item.get("role") not in {"trend", "youtube_api"},
                    "Replay requires dated evidence and cannot use present-day trend/API data")
    events = {key: verify_event(event, evidence, cutoff, window_start) for key, event in indexed(data, "events").items()}
    require(len(events) <= config["run"]["event_limit"], "Event limit exceeded")
    sources = {key: validate_source(source, evidence, cutoff, mode) for key, source in indexed(data, "sources").items()}
    urls = [source["url"] for source in sources.values()]
    require(len(urls) == len(set(urls)), "Duplicate video URL: reuse the existing Source ID")
    candidates = []
    for topic in indexed(data, "topics").values():
        event_id, source_id = topic.get("event_id"), topic.get("source_id")
        require(event_id in events and (source_id is None or source_id in sources), "Invalid event or source reference")
        event, source = events[event_id], sources.get(source_id)
        candidate = {**topic, "readiness": evaluate_topic(topic, event, source, evidence, cutoff, mode),
                     "score": score_topic(topic, evidence, weights)}
        candidate["eligible_for_top"] = (event["verification"] == "verified"
                                         and event["window_state"] in {"in_window", "resurfaced"}
                                         and not (source and source["rights"] == "denied"))
        candidates.append(candidate)
    candidates.sort(key=lambda item: (-item["score"]["points"], -item["score"]["coverage"], item["id"]))
    top = [item["id"] for item in candidates if item["eligible_for_top"]][:config["run"]["top"]]
    return {"version": 1, "as_of": str(cutoff), "window_start": str(window_start),
            "timezone": config["run"]["timezone"], "mode": mode,
            "gaps": strings(data, "gaps"), "top_ids": top, "topics": candidates,
            "events": events, "sources": sources, "evidence": evidence}
