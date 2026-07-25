# 显式角色前缀缓存与场次记忆：当前实现

更新日期：2026-07-25

本文只描述当前代码路径，不是未来设计草案。真实方舟验收数据见
[方舟显式前缀缓存验收报告](方舟显式前缀缓存验收报告_2026-07-25.md)。

## 1. 核心结论

主回复模型采用以下唯一链路：

```text
一个角色
  └─ 一个显式前缀缓存根响应
       ├─ character_prompt
       ├─ 固定中文口语回复规则
       └─ <ACT:emotion.intent.intensity[.style]> 动作协议

每条普通弹幕
  └─ previous_response_id = 同一个角色根响应 ID
     input = 当前 UID 的动态 JSON
```

弹幕 A 的回复 ID 不会成为弹幕 B 的 `previous_response_id`。因此不同观众共享稳定角色
前缀的缓存收益，但不会共享对话链或彼此的记忆。

## 2. “首次开播 / 重置上下文”

该按钮只在本机执行上下文重新绑定和诊断刷新：

- 读取当前角色配置；
- 绑定角色自己的 SQLite 和记忆/动作配置；
- 刷新“记忆透视”中的真实预览；
- 不调用主 LLM；
- 不创建、更新或删除方舟缓存；
- 不删除 SQLite 长期记忆。

如果直播正在运行，新的绑定会在下一次开播生效。测试使用拦截网络访问的方式确认，
重置路径没有任何远程 API 调用。

## 3. “一键开播”

主进程完成角色配置、动作注册表和动作协议加载后，先创建显式前缀缓存，再开始接收
普通弹幕。创建请求等价于：

```json
{
  "model": "doubao-seed-2-0-lite-260428",
  "input": [
    {
      "role": "system",
      "content": "<character_prompt + 固定回复规则 + 动作协议>"
    }
  ],
  "store": true,
  "caching": {
    "type": "enabled",
    "prefix": true
  },
  "expire_at": "<当前时间 + ARK_PREFIX_CACHE_MAX_SECONDS>",
  "thinking": {
    "type": "disabled"
  }
}
```

创建请求不是流式请求。只有服务端返回有效响应 ID 后，直播才会处理普通弹幕。如果创建
失败，程序会拒绝发送未缓存的完整人设请求，不会静默退回“每条弹幕重发完整 system
prompt”的高 token 路径。

`ARK_PREFIX_CACHE_MAX_SECONDS` 默认 43200 秒（12 小时），允许范围 3600 到
604800 秒。它只是进程异常退出时的安全到期上限；正常下播会立即主动删除。

## 4. 每条普通弹幕发送什么

前缀创建成功后，每条普通弹幕只发送：

```json
{
  "model": "doubao-seed-2-0-lite-260428",
  "previous_response_id": "<本场角色前缀根响应 ID>",
  "input": [
    {
      "role": "user",
      "content": "{\"live_state\":{},\"viewer\":{...},\"recent_viewer_dialogue\":[...],\"viewer_memories\":[...],\"message\":\"...\"}"
    }
  ],
  "max_output_tokens": 120,
  "thinking": {
    "type": "disabled"
  },
  "stream": true
}
```

这里没有 `system` 消息，也没有完整人设重发。

动态 JSON 字段：

| 字段 | 内容 |
|---|---|
| `live_state` | 当前公开直播状态，例如话题、歌曲和阶段 |
| `viewer` | 当前消息的 `platform`、`room_id`、`user_id`、`nickname` |
| `recent_viewer_dialogue` | 当前角色下、仅当前 UID 最近 24 小时的跨场次已完成对话；UI 可设置 2–10 组 |
| `viewer_memories` | 仅当前 UID 被召回的已确认长期记忆，默认 Top-5 |
| `message` | 当前弹幕原文 |

即使某个 UID 是本场首次发言，只要过去 24 小时内在同一角色下有“弹幕 + 已完成回复”，
也会按时间召回。数量上限在控制台开播前设置为 2–10 组，开播后锁定；超过 24 小时、
其他角色或其他 UID 的对话不会出现。长期记忆仍按当前 UID 独立召回。

点歌命令、本机显式动作命令、重复消息、系统通知和被平台过滤的内容不进入这条普通
对话链路，因此不会产生主 LLM 请求。

## 5. 缓存根与对话状态的关系

`previous_response_id` 在这里仅引用“角色前缀根”，不是观众会话链：

```text
角色前缀根 resp_role
  ├─ UID-A 第 1 条（previous_response_id = resp_role）
  ├─ UID-B 第 1 条（previous_response_id = resp_role）
  ├─ UID-A 第 2 条（previous_response_id = resp_role）
  └─ UID-B 第 2 条（previous_response_id = resp_role）
```

每条回复生成出的新 response ID 都不会写回 `_prefix_response_id`。对话连续性来自本机
SQLite 组装的 `recent_viewer_dialogue`，而不是方舟响应链。

## 6. 下播、异常与计费边界

点击“结束直播”后：

1. 停止新弹幕并收尾当前任务；
2. 主进程调用 `DELETE /responses/{角色前缀根响应 ID}`；
3. 无论某条弹幕是否生成失败，删除都位于 `finally` 清理路径；
4. 若主进程被外部终止、来不及执行清理，控制台进程还会进行一次补偿删除；
5. 服务端返回 404 视为目标已经不存在；
6. 即使两次删除都因断网失败，`expire_at` 仍限制最长存储时间。

方舟缓存存储按自然小时计费，所以“开播时创建、下播时立即删除”比跨场次长期保留更适合
当前角色前缀。即使一次短测试也可能落入一个自然小时存储计费周期，不能用秒数线性外推。

## 7. 记忆写入与场次结束

直播期间：

- 原始弹幕与 AI 回复按 `session_id + platform + user_id` 写入 SQLite；
- 主回复请求只召回当前 UID；
- 不调用记忆提取模型，不在直播中修改长期记忆。

下播后：

- 独立的低成本记忆模型按 UID 整理本场消息；
- 所有候选变更经过证据、UID、敏感信息和结构校验；
- 只有完整任务成功才在单个 SQLite 事务中提交；
- 失败任务可幂等重试。

主回复模型的显式角色前缀缓存与场次后记忆整理是两条独立链路。

## 8. 可观测性

“记忆透视”显示：

- 当前角色和记忆库；
- 重置时是否向 LLM 发送内容；
- 开播前缀创建请求的完整预览；
- 假设弹幕对应的真实动态 JSON；
- 实际前缀响应 ID、到期时间和删除状态；
- 主模型返回的 `cached_tokens`、总输入、未缓存输入和缓存命中率；
- 明确标注命中对象是完整角色 system 前缀，并列出人设、固定规则和动作协议三部分；
- 将当前 UID、弹幕、最近对话、长期记忆和直播状态还原为可读列表，而不是转义 JSON；
- 默认显示可读摘要，需要排错时可切换到完整原始 JSON；
- 下播后是否已成功删除。

日志中的 `LIVE_INSPECT` 事件包括：

- `prefix_cache_create_request`
- `prefix_cache_created`
- `llm_request`
- `llm_usage`
- `prefix_cache_deleted`
- `prefix_cache_delete_failed`

日志不会记录 API Key。

## 9. 回归测试

本地测试覆盖：

- 重置上下文不访问远程 API；
- 前缀创建请求的参数和前缀内容；
- 未创建缓存时拒绝普通弹幕；
- 多个 UID 始终引用同一个角色根；
- 普通弹幕请求不重发 system；
- 主请求失败后仍删除缓存；
- 控制台状态和缓存 token 解析。

真实方舟测试另外覆盖 10 种弹幕、两个合成 UID、首次/后续上下文、缓存 token 命中和
删除结果。报告中不保留可复用的完整响应 ID。
