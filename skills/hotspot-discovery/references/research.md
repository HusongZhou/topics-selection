# `research.json` 输入约定

顶层为一个对象。日期按配置时区换算为 `YYYY-MM-DD`。未知时间、数字或评分用 `null`，列表无项目用 `[]`。以下空对象可渲染为无合格候选的报告。替换示例日期与缺项，按需填入下列记录。

```json
{
  "as_of": "2026-12-05",
  "mode": "live",
  "gaps": ["本轮未取得可核实的原始资料。"],
  "evidence": [],
  "events": [],
  "sources": [],
  "topics": []
}
```

`as_of` 是截止日，若另指定起点加 `window_start`，首尾都计入。 `mode` 取 `live` 或 `replay`。在 `gaps` 写明实际覆盖和限制。`research_calls`、`model_tokens`、`model_cost` 只记录实际可见的用量。四组记录各自用唯一字符串 `id`，引用必须指向同一输入的对应记录。

## evidence 与 events

- 每条证据有 `id`、`url`、`title`、`origin`、`role`、`note`、`published_on`、`observed_on`。写直接支持的事实和条件，区分原稿发布与本次观察。相同通稿、通讯社稿及转载共用原始稿源 `origin`。
- `role` 取一手 `primary`、独立报道 `independent`、讨论 `discussion`、榜单 `trend`、竞争样本 `sample` 或接口元数据 `youtube_api`。回放证据必须有发布日期，渲染器不接受回放中的 `trend` 和 `youtube_api`。
- 每个事件写 `id`、`title`、`background`、`occurred_on`、`reported_on`、`impact`、`claims`、`heat_evidence_ids`。每条断言含 `text` 和 `evidence_ids`，已知冲突加 `conflict: true`。普通事件 `standard` 的每条断言需一手来源或两份独立报道，重大事件 `high` 需一手加独立报道且有发生日期。程序只查角色、稿源、域名和日期，仍需核实各来源是否确实支持该断言。
- 窗口优先看发生日，缺失时才用报道日。旧题填 `revival_evidence_ids`，指向窗口内的新进展或新讨论的发布日期，实榜用观测日。单有新抓取、视频 API 或竞争样本不足以让旧事重新入榜。热度单独记地区、榜单、时间和原指标，不能把海外讨论量写成中文需求。

## sources 与片段

- 每个视频写 `id`、`platform`（`youtube` / `x` / `official`）、`url`、`title`、`publisher`、`published_on`、`summary`、`relationship`、`captions`、`access`、`rights`、`rights_or_access_note` 和 `evidence_ids`。官网须确有视频，回放须有视频发布日期。同一原片复用同一个 ID，短链、带时间参数的链接会归一。
- 能核实时保留带时区的 `published_at`、原片正整数秒数 `duration_seconds`、`audio_language`、`caption_note`。英文字幕状态 `captions` 取 `available` / `missing` / `unknown`。取得路径 `access` 取 `confirmed` / `pending` / `unavailable`。翻译、剪辑及传播的依据 `rights` 取 `confirmed` / `pending` / `denied`。任何确认都说明依据并关联证据。公开可播放本身不能证明可取得或转载。
- 选题的 `clip` 取 `null` 或包含 `start_seconds`、`end_seconds` 与 `evidence_ids` 的对象。两端都须与所选版本对应，起点早于终点，终点不超过原片时长。单独的章节起点可写进 `points`，保留 `clip: null`。合集和单场要各自核对时码。

## topics 与排序

每题写 `id`、`event_id`、`source_id`（无合适素材用 `null`）、`title`（中文候选标题）、`angle`（首屏看点）、`why_now`、`points`（1–3 条）、`next_action`、`minutes`（预计成片分钟数）、`format`（`whole` / `excerpt` / `undecided`）、`clip`、`search`、`competition`、`ratings`。

- `search` 按 `youtube`、`x`、`official` 各一条，字段为 `platform`、实际检索词数组 `queries` 和 `state`。找到线索用 `found`，查过无合适素材用 `not_found`，本轮不可查用 `unavailable` 并允许空查询。选中素材对应的平台必须是 `found`。
- `competition` 含 `state`、`note`、`queries`、`evidence_ids`。不可查用 `unknown`。已抽样用 `sampled` 并写 `observed_on`、实际查看数 `examined` 和站内或站外抽样范围。只引用匹配的稿件，无匹配写“样本中未观察到”。回放不要使用今天的检索结果推断当时竞争。
- `ratings` 可填 `timeliness`、`audience`、`information_gap`、`standalone`、`source_quality`、`competition_and_effort`。每项含 `level`（整数 0–2）、`reason` 和 `evidence_ids`。未知项为 `null` 或省略。0 表示有证据的低分。评分不用 API 数据。标题和元数据无法证明独立观看价值，回到原片、官方文字或章节。中文受众用途可作编辑判断，热度未知仍保留。
- 仅事实已核且在窗口内或有新证据的题能入选，明确拒绝授权的素材排除。按有据得分、覆盖权重依次降序，仍相同按 ID 升序。以 `top_ids` 为准。另看 `readiness` 判断能否在用户选定后交接，历史回放只用于检验证据与排序。
