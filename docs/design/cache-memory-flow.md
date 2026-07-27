# 直播缓存与记忆流程图

更新日期：2026-07-25

```mermaid
flowchart TB
    RESET["首次开播 / 重置上下文"] --> LOCAL["仅本机重新绑定角色、SQLite、动作配置"]
    LOCAL --> NOAPI["不请求 LLM<br/>不创建或删除缓存"]

    START["一键开播"] --> LOAD["加载角色人设与动作协议"]
    LOAD --> CREATE["创建一个显式角色前缀根<br/>system = 人设 + 固定规则 + 紧凑字段协议 + 动作协议"]
    CREATE --> READY{"方舟返回有效 response_id？"}
    READY -->|"否"| REFUSE["拒绝未缓存普通弹幕<br/>不回退到完整人设重发"]
    READY -->|"是"| RECEIVE["开始接收普通弹幕"]

    RECEIVE --> FILTER["平台过滤、去重、命令分流"]
    FILTER -->|"普通弹幕"| UID["按当前角色 + UID 读取<br/>过去 24 小时跨场次对话 2–10 组<br/>+ 长期记忆 Top-K"]
    UID --> REQUEST["紧凑动态 JSON<br/>n 昵称 + h 对话 + m 记忆 + s 非空状态 + q 弹幕<br/>平台 / UID / 房间仅本地路由，不发送"]
    CREATE --> ROOT["固定角色前缀根 ID"]
    ROOT --> TURN["每条弹幕 previous_response_id<br/>都指向同一个根"]
    REQUEST --> TURN
    TURN --> LLM["主回复 LLM 流式生成<br/>中文台词 + 可选 ACT 情绪 + MOTION 身体动作"]
    LLM --> SAVE["保存当前 UID 的弹幕与回复"]
    LLM --> TTS["TTS 与本地动作解析<br/>同句 ACT + MOTION 先组合再执行"]
    SAVE --> RECEIVE

    END["结束直播"] --> DRAIN["停止新弹幕并收尾任务"]
    DRAIN --> DELETE["主动 DELETE 角色前缀根"]
    DELETE --> MEMORY["独立记忆模型按 UID 整理场次"]
    DELETE -.-> COMP["主进程意外退出时<br/>控制台补偿删除"]
    CREATE -.-> EXPIRE["expire_at 安全上限<br/>默认 12 小时"]
```

关键约束：

- 重置上下文不是开播，不会访问主 LLM。
- 一个角色在一场直播中只有一个显式前缀根。
- 所有 UID 共享该根的稳定人设缓存，但动态 JSON 在本地严格按 UID 隔离。
- 任意弹幕生成出的回复 ID 都不会成为下一条弹幕的父节点。
- 下播主动删除；`expire_at` 只处理断网、崩溃等异常。
- 普通对话失败不会触发“完整人设逐条重发”的高 token 保底。
