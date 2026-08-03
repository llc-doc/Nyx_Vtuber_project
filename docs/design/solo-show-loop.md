# Nyx Solo Show Loop 0.3

## 目标与边界

Solo Show Loop 把“没有弹幕”视为默认直播状态，而不是异常或等待状态。Nyx 应能从自己的人格、兴趣、开放线程和可靠材料中启动一段内容，持续推进并兑现一个明确承诺；观众输入可以改变路线，但不是节目继续运行的燃料。

0.3 已完成的是可运行的状态、事实与纠错闭环，不代表内容质量已经通过真实直播验证。它保持现有一次流式 Actor → TTS 路径，不增加第二次回复排序，也不让本地关键词规则替 Nyx 选择语义走向。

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
| `payoff_kind` | `insight / decision / reveal / result / callback` 之一 |
| `status` | `inactive / active / closing / completed` |

允许的阶段为：

```text
hook → develop → challenge → rehook → audience_window → payoff
```

这不是固定脚本。Executive 可以跳过或改变中间阶段、随时提前收束；六个 spoken beat 只是防止无界拖延的硬上限，不是六步节目单。同一段内不能连续重复阶段或复述相同 `new_information`。新段落从 `start` 开始；后续提案选择 `advance`、`close`，或在观众反馈让旧路线失效时用 `replace`。`close` 必须给出具体 payoff 及其类型。

## 运行链路

```text
StageState / CharacterConstitution / TopicGraph / recent events
  → Nyx Executive 单次语义决策
  → StageProposal(segment action + phase + promise + entry summary)
  → PolicyGate
  → Actor 一次流式发言
  → show.beat.completed（此时才提交 Topic 与段落事实）
  → clip.candidate（hook/challenge/rehook/payoff）
  → show.segment.completed（close 时）
```

PolicyGate 会拒绝：

- 活动段落未关闭时启动另一个段落；
- 在没有活动段落时推进或关闭；
- 使用错误 `segment_id` 推进其他段落；
- 未注册的段落动作或阶段。
- 空 Topic、缺失事实类型、无来源的 grounded 陈述；
- 用 `advance/close` 悄悄更换当前 Topic，或用相同 Topic 伪装 `replace`；
- 没有引用实际弹幕事件的纠正/转向，以及未使用 grounded 模式的事实纠正；
- 观众纠正已使路线失效，却仍以 `advance` 延续旧路线；此时必须 `close` 或 `replace`；
- 没有具体 payoff 或 payoff 类型的关闭动作。

Executive 输出采用紧凑 v3 JSON。基础字段为 `origin`、`why_nyx_cares`、`topic`、
`segment_action`、`segment_phase`、`hook`、`new_information`、`content_mode`、
`audience_effect` 和 `factual_anchors`；`start/replace` 才需要 `segment_promise`，`close` 才需要
`payoff/payoff_kind`。revision、segment ID、priority、interrupt policy、分支树和退出条件由
本地状态拥有，不再要求模型复制或由兼容逻辑偷偷修复。`grounded` 只能引用近期已接受事件
的 `anchor_id`。截断、
Markdown 或非法 JSON 会作为可恢复的 `nyx.executive.rejected` 记录；连续两次会进入
退避窗口。如果请求期间弹幕、接管或其他舞台事件已经改变 revision，旧结果只记录为
`nyx.executive.superseded`，不会显示成直播故障，也不会执行。

`audience_effect=correct/redirect/engage` 必须引用触发它的 `audience.message`
事件锚点，不能把模型自称“受观众影响”当作证据。事实纠正必须标记为 `grounded`；若纠正
推翻了当前路线，Executive 要明确关闭旧段落或创建替换段落。这样观众输入对后续聊天走向
的影响由 EventLog 和状态迁移证明，而不是只依赖提示词中的一句要求。

EventLog 仍可回放旧记录；新云端输出若缺少 Topic、内容类型、纠错效果或关闭契约会被明确拒绝，不再用旧默认值把不完整语义伪装成可执行计划。

Executive 只接收十条去重后的近期事件：自主 Actor 台词由匹配的
`show.beat.completed` 表示，不再同时重复发送 `actor.turn.completed`。Actor 只看到本次
方向、新信息、表达方式、事实锚点和条件式 promise/payoff，不接收 Executive 的分支树、
内部动机、事务 ID 或过期计划。实际播出的台词而非预写摘要会成为 OBS 随机进入摘要；关闭
段落时，实际台词也会成为公开 payoff，计划值只保留为审计字段。

## 零观众表达规则

Actor 的直播协议已明确：

- `audience_messages_seen == 0` 时不得等待回答；
- 不询问“有人吗”，不把沉默描述成失败；
- 每个 turn 只完成一个清晰节拍；
- `rehook` 要让刚进入的人理解当前问题、进度和未兑现承诺；
- 提问可以提供参与入口，但 Nyx 必须能自行选择下一分支继续。

弹幕快通道只向 Actor 提供场景、能量、当前主题/阶段和最近实际完成的舞台台词，不发送
Executive 的内在动机、分支、承诺/兑现计划、事件时间戳或内部标识。新弹幕在到达时即写入
EventLog；若 Nyx 正在自主发言，播放会在下一个 PCM 块前停止，未完成 beat 记为
`actor.turn.interrupted/show.beat.interrupted`，不会写入 TopicGraph，TTS 云任务同时取消。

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
本地半句输出、Executive 输出拒绝原因、已过时规划、空 Topic、内容类型、事实锚点、
观众纠错/转向、路线替换、播放中断、payoff 契约、话题重开、阶段违规、相邻自主回合
高相似度、切片候选和人工干预次数。

## 下一道真实通过门

自动测试只能证明协议和回放正确。下一步必须录制至少三场 30 分钟无弹幕试播，并执行随机进入盲测：每场随机抽取十个时间点，让评审只看后续 60 秒，判断是否能说明“Nyx 正在做什么、为什么值得继续、承诺何时兑现”。失败样本、云费用、重复表达、未收束段落和人工救场都必须保留。
