# Nyx Solo Show Loop 0.1

## 目标与边界

Solo Show Loop 把“没有弹幕”视为默认直播状态，而不是异常或等待状态。Nyx 应能从自己的人格、兴趣、开放线程和可靠材料中启动一段内容，持续推进并兑现一个明确承诺；观众输入可以改变路线，但不是节目继续运行的燃料。

0.1 已完成的是可运行的状态与事件闭环，不代表内容质量已经通过真实直播验证。它保持现有一次流式 Actor → TTS 路径，不增加第二次回复排序，也不让本地关键词规则替 Nyx 选择语义走向。

## 节目段落状态

`StageState.show_segment` 是由 EventLog 确定性派生的公开节目状态：

| 字段 | 用途 |
|---|---|
| `segment_id` | 同一段内容跨多个 Actor turn 的稳定标识 |
| `title` | 当前问题或内容主题 |
| `promise` | 继续观看将得到的判断、结果或作品 |
| `phase` | 当前节目节拍 |
| `beat_index` | 已接受的段落节拍序号 |
| `entry_summary` | 随机进入的观众此刻需要知道的一句话 |
| `intervention_cue` | 沉默观众也能理解的低门槛介入方式 |
| `payoff` | 关闭段落时实际兑现的结果 |
| `status` | `inactive / active / closing / completed` |

允许的阶段为：

```text
hook → develop → challenge → rehook → audience_window → payoff
```

这不是固定脚本。Executive 可以跳过、重复或改变中间阶段，但新段落必须从 `start` 开始；后续提案必须复制活动 `segment_id` 并选择 `advance` 或 `close`；只有真正交付承诺的节拍才能 `close`。

## 运行链路

```text
StageState / CharacterConstitution / TopicGraph / recent events
  → Nyx Executive 单次语义决策
  → StageProposal(segment action + phase + promise + entry summary)
  → PolicyGate
  → Actor 一次流式发言
  → show.beat.completed
  → clip.candidate（hook/challenge/rehook/payoff）
  → show.segment.completed（close 时）
```

PolicyGate 会拒绝：

- 活动段落未关闭时启动另一个段落；
- 在没有活动段落时推进或关闭；
- 使用错误 `segment_id` 推进其他段落；
- 未注册的段落动作或阶段。

Executive 输出采用紧凑的条件式 JSON：所有提案只要求基础语义字段；`start` 才需要
`segment_promise`，`advance/close` 才需要活动 `segment_id`，`close` 才需要
`payoff`。字段和总 JSON 都有本地长度上限，并为云端输出保留 token 余量。截断、
Markdown 或非法 JSON 会作为可恢复的 `nyx.executive.rejected` 记录；连续两次会进入
退避窗口。如果请求期间弹幕、接管或其他舞台事件已经改变 revision，旧结果只记录为
`nyx.executive.superseded`，不会显示成直播故障，也不会执行。

旧版不含段落字段的 `StageProposal` 仍可回放；Nyx Executive 对旧格式云响应会向后兼容地推断 `start/hook` 或 `advance/develop`。

## 零观众表达规则

Actor 的直播协议已明确：

- `audience_messages_seen == 0` 时不得等待回答；
- 不询问“有人吗”，不把沉默描述成失败；
- 每个 turn 只完成一个清晰节拍；
- `rehook` 要让刚进入的人理解当前问题、进度和未兑现承诺；
- 提问可以提供参与入口，但 Nyx 必须能自行选择下一分支继续。

弹幕快通道只向 Actor 提供场景、能量、当前主题/立场和简短段落摘要，不发送 Executive
的内在动机、分支、承诺/兑现计划、事件时间戳或内部标识。TTS 仍可按逗号切块降低首音
等待，但口播预算和弹幕抢占只在句号、问号、感叹号等真正完整句边界生效。

NO.2 profile 的首轮节奏参数为：空闲 6 秒后允许规划、最短间隔 18 秒、每小时最多 60 个自主 turn、单段最多连续 6 个 turn 后进入较长呼吸窗口。它们是试播初值，不是行业指标；必须依据实际首音、成本和盲测结果继续调整。

## OBS 与操作台

每次接受舞台事件后都会原子更新：

- `output/show_card.txt`：OBS 文本源可直接勾选“从文件读取”；
- `output/show_card.json`：后续浏览器叠层或外部工具使用的结构化版本。

卡片只包含公开、去身份化的段落信息。QML 操作台同步显示段落标题、阶段、节拍序号、承诺和随机进入提示。操作员只能观察、暂停、恢复或紧急停止，不负责替 Nyx 决定段落路线。

## 录播分析

直播结束后运行：

```powershell
python scripts/analyze_solo_show.py output/logs/stage_events.jsonl
```

使用 `--json` 可得到结构化报告。报告包含段落完成率、未收束段落、平均节拍数、随机进入
提示覆盖率、弹幕回复覆盖率与 P95 首音频延迟、抢占次数、供应商截断、内部标记泄露、
本地半句输出、Executive 输出拒绝原因、已过时规划、话题重开、阶段违规、相邻自主
回合高相似度、切片候选和人工干预次数。

## 下一道真实通过门

自动测试只能证明协议和回放正确。下一步必须录制至少三场 30 分钟无弹幕试播，并执行随机进入盲测：每场随机抽取十个时间点，让评审只看后续 60 秒，判断是否能说明“Nyx 正在做什么、为什么值得继续、承诺何时兑现”。失败样本、云费用、重复表达、未收束段落和人工救场都必须保留。
