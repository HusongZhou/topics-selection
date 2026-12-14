# topics-selection

为中文视频筛选海外 AI、科技和商业选题。工具收集线索、校验研究稿、生成带证据的候选报告，并按报告名次提取原片。选题能否交给制作环节，还要人工核实来源、字幕和使用权限。

## 使用

需要 Python 3.11 或更高版本，只用标准库。在仓库根目录执行命令。完整流程见[选题说明](skills/hotspot-discovery/SKILL.md)，来源、时区和排序权重在[配置文件](config/sources.toml)中。

1. 每轮使用独立目录。若要联网收集线索，运行 `python -X utf8 -m hotspot collect --run-dir runs/demo`，查看 `signals.json` 中的来源状态。知乎和可选的 YouTube 元数据查询分别从环境变量 `ZHIHU_ACCESS_SECRET` 和 `YOUTUBE_API_KEY` 读取凭据。
2. 核实材料，按[输入约定](skills/hotspot-discovery/references/research.md)编写 `runs/demo/research.json`。离线试用时可直接用该页的空报告示例，跳过采集。
3. 运行 `python -X utf8 -m hotspot render --run-dir runs/demo`，查看同目录的 `report.md` 和 `candidates.json`。
4. 若报告列出了第二名，用 `python -X utf8 -m hotspot pick --run-dir runs/demo --rank 2` 读取该候选的原片、证据与待办。命令不会下载视频或改写报告。

## 测试与公开范围

运行 `python -X utf8 -m unittest discover -s tests -v`。测试使用临时目录、模拟响应和合成数据，无需密钥或网络。GitHub Actions 对主分支推送和面向主分支的拉取请求运行检查，也可手动触发。

公开范围由 [`.gitignore`](.gitignore) 逐项列出。运行结果、素材、账号档案和研究笔记只保存在本地。忽略规则不会清除已提交的历史，公开前应检查所有待推送的提交。
