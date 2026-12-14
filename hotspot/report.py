from .workflow import DIMENSIONS


PLATFORM_LABELS = {"youtube": "YouTube", "x": "X", "official": "发布方官网"}
CHECK_LABELS = {"found": "找到线索", "not_found": "已查未找到合适素材", "unavailable": "本轮不可查"}
FACT_LABELS = {"verified": "已核", "conflict": "证据冲突", "insufficient": "证据不足"}


def plain(value):
    return str(value).replace("\n", " ").replace("\r", " ").replace("[", "\\[").replace("]", "\\]").replace("<", "&lt;")


def evidence_links(ids, evidence):
    return " ".join(f"[{plain(evidence[key]['title'])}](<{evidence[key]['url']}>)" for key in dict.fromkeys(ids))


def value_or_unknown(value):
    return "未知" if value is None else plain(value)


def timestamp(seconds):
    minutes, sec = divmod(int(seconds), 60)
    hours, minute = divmod(minutes, 60)
    return f"{hours:02}:{minute:02}:{sec:02}"


def shortlist(top, sources):
    def cell(value):
        return plain(value).replace("|", r"\|")

    lines = ["| 编号 | 选题与原片 | 原片时长 | 看点 | 制作状态 |", "|---:|---|---:|---|---|"]
    for rank, topic in enumerate(top, 1):
        title = cell(topic["title"])
        source = sources.get(topic.get("source_id"))
        duration = "未知"
        if source:
            url = source["url"].replace("|", "%7C")
            title = f"[{title}](<{url}>) · {cell(source['publisher'])}"
            if source.get("duration_seconds") is not None:
                duration = timestamp(source["duration_seconds"]).removeprefix("00:")
        lines.append(f"| {rank} | {title} | {duration} | {cell(topic['angle'])} | {topic['readiness']['status']} |")
    return lines + [""]


def candidate_lines(rank, topic, review):
    event = review["events"][topic["event_id"]]
    source = review["sources"].get(topic.get("source_id"))
    evidence = review["evidence"]
    readiness, score = topic["readiness"], topic["score"]
    unknown = 100 - score["coverage"]
    lines = [f"### {rank}. {plain(topic['title'])}", "",
             f"**{readiness['status']}** · 已支持 **{score['points']:g}/100** · 未知权重 {unknown} · 待人工审核", "",
             f"{plain(topic['why_now'])}", "",
             f"- **事件**　{plain(event['title'])}。{plain(event['background'])}"
             f" 发生 {value_or_unknown(event.get('occurred_on'))}，报道 {value_or_unknown(event.get('reported_on'))}。",
             f"- **中文角度**　{plain(topic['angle'])}",
             f"- **核心观点**　{'；'.join(map(plain, topic['points']))}",
             f"- **下一步**　{plain(topic['next_action'])}"]
    if readiness["blockers"]:
        lines.append(f"- **制作阻碍**　{'、'.join(readiness['blockers'])}")
    if event["window_state"] == "resurfaced":
        lines.append(f"- **旧题回看**　窗口内有新讨论或进展。 {evidence_links(event['revival_evidence_ids'], evidence)}")
    if event["heat_evidence_ids"]:
        for key in event["heat_evidence_ids"]:
            signal = evidence[key]
            observed = value_or_unknown(signal.get("observed_on"))
            lines.append(f"- **关注度证据**　{plain(signal['note']).rstrip('。')}（观测 {observed}）。 {evidence_links([key], evidence)}")
    else:
        lines.append("- **关注度证据**　未知。")
    if source:
        dates = f"{plain(source['publisher'])} · {value_or_unknown(source.get('published_on'))}"
        lines += [f"- **原始素材**　[{plain(source['title'])}](<{source['url']}>)（{dates}）。"
                  f" {plain(source['summary'])} {plain(source['relationship'])}"]
        if source.get("rights_or_access_note"):
            lines.append(f"- **取得与权利**　{plain(source['rights_or_access_note'])} {evidence_links(source['evidence_ids'], evidence)}".rstrip())
    else:
        lines.append("- **原始素材**　暂未找到符合该角度的视频。")
    clip = topic.get("clip")
    clip_text = f"{timestamp(clip['start_seconds'])}–{timestamp(clip['end_seconds'])}。 {evidence_links(clip['evidence_ids'], evidence)}" if clip else "未知"
    duration = str(topic["minutes"]) + " 分钟" if topic.get("minutes") is not None else "待评估"
    lines.append(f"- **成片目标**　{duration}，片段起止 {clip_text}")
    for check in topic["search"]:
        queries = "（" + "；".join(map(plain, check["queries"])) + "）" if check["queries"] else ""
        lines.append(f"- **{PLATFORM_LABELS[check['platform']]}**　{CHECK_LABELS[check['state']]}{queries}。")
    competition = topic["competition"]
    scope = "未知"
    if competition["state"] == "sampled":
        scope = f"{competition['observed_on']} 抽查 {competition['examined']} 条，观察到 {len(set(competition['evidence_ids']))} 条相关结果"
    query_text = "（" + "；".join(map(plain, competition["queries"])) + "）" if competition["queries"] else ""
    lines.append(f"- **B 站竞争**　{scope}。{plain(competition['note'])}{query_text} {evidence_links(competition['evidence_ids'], evidence)}".rstrip())
    lines += ["", "**事实核对**", ""]
    lines += [f"- {FACT_LABELS[claim['status']]} · {plain(claim['text'])} {evidence_links(claim['evidence_ids'], evidence)}".rstrip()
              for claim in event["claims"]]
    lines += ["", "**评分依据**", ""]
    for key, item in score["breakdown"].items():
        number = "未知" if item["level"] is None else f"{item['points']:g} 分"
        suffix = "" if item["level"] is None else f"。{plain(item['reason'])} {evidence_links(item['evidence_ids'], evidence)}"
        lines.append(f"- {DIMENSIONS[key]}（权重 {item['weight']}）　{number}{suffix}")
    return lines + [""]


def markdown(review):
    title = "真实热点演示" if review["mode"] == "live" else "历史证据回放"
    lines = [f"# {review['as_of']} 热点选题", "",
             f"{title} · {review['window_start']} 至 {review['as_of']} · {review['timezone']}", ""]
    lookup = {topic["id"]: topic for topic in review["topics"]}
    top = [lookup[key] for key in review["top_ids"]]
    ready = sum(topic["readiness"]["ready_for_handoff"] for topic in top)
    if top:
        lines += [f"本轮推荐 **{len(top)}** 条，其中 **{ready}** 条可在选定后人工交接。", ""]
        lines.extend(shortlist(top, review["sources"]))
    lines += ["## Top 选题", ""]
    if not top:
        lines += ["本轮证据不足，暂未形成可推荐的选题。", ""]
    for rank, topic in enumerate(top, 1):
        lines.extend(candidate_lines(rank, topic, review))
    other = [topic for topic in review["topics"] if topic["id"] not in review["top_ids"]]
    if other:
        lines += ["## 其他候选", ""]
        for topic in other:
            event = review["events"][topic["event_id"]]
            blockers = "、".join(topic["readiness"]["blockers"]) or "未入 Top"
            gap = next((claim["text"] for claim in event["claims"] if claim["status"] != "verified"), None)
            gap = f" 待核断言：{plain(gap)}。" if gap else ""
            lines.append(f"- {plain(topic['title'])} · {blockers}。{gap} {plain(topic['next_action'])}")
        lines.append("")
    if review["gaps"] or review.get("collection"):
        lines += ["## 覆盖与缺项", ""]
        lines += [f"- {plain(gap)}" for gap in review["gaps"]]
        for item in review.get("collection", {}).get("providers", []):
            detail = f"，{plain(item['detail'])}" if item.get("detail") else ""
            lines.append(f"- `{plain(item['id'])}` · {plain(item['status'])} · {item['count']} 条{detail}。")
        lines.append("")
    return "\n".join(lines)
