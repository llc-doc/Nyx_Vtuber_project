# Nyx Live operator guide

## Qt Quick 直播控制台

项目提供基于 **PySide6 + Qt Quick/QML** 的原生直播控制台。界面进程只读取轻量配置；Live2D、LLM 与 TTS 会在点击“一键开播”后才初始化，避免打开控制台时加载大模型。

| 主控制台 | 动作配置 |
|---|---|
| ![Qt Quick 直播控制台](live_console_preview.png) | ![动作配置](action_configuration_preview.png) |
| 欢迎配置 | 观众记忆管理 |
| ![欢迎配置](welcome_configuration_preview.png) | ![观众记忆管理](memory_manager_preview.png) |
| 诊断透视 | API 设置 |
| ![诊断透视](diagnostics_preview.png) | ![API 设置](api_settings_preview.png) |

截图通过当前 `LiveConsole.qml` 和合成公开角色实际生成，不包含本机模型名、房间号、
Cookie 或 API Key。维护者可运行
`python tools/render_console_screenshot.py` 一次重新生成全部六张。

首次安装：

```powershell
python -m pip install -e ".[ui]"
Copy-Item .env.example .env
```

以后从仓库根目录双击 `start_nyx_live.cmd`，或在终端运行：

```powershell
.\start_nyx_live.cmd
```

控制台打开不等于已经开播。确认角色模型显示“已就绪”、所选服务正确且“API 设置”
没有缺失提示后，点击右上角 **“一键开播”**。按钮会保存当前选择、启动
`python -m ai_vtuber.runtime` 子进程，并依次初始化所选弹幕、LLM、TTS、VTS 与记忆
链路；点击“结束直播”会通过本机控制端口安全关闭它们。

控制台支持：

- 选择 Live2D 角色配置，并同时绑定该角色的人设、独立记忆库、动作注册表和表情通道；
- 切换 LLM 提供方与模型；
- 切换 TTS 提供方、模型与音色；
- “首次开播 / 重置上下文”准备入口（重新绑定上下文，不删除 SQLite 长期记忆）；
- 一键开播创建角色显式前缀缓存，安全结束时立即删除；
- “记忆透视”默认以可读分区显示缓存命中对象、命中率、未缓存输入、当前 UID 对话与
  长期记忆；需要排错时可切换到完整原始 JSON；
- 下播后由 Doubao 2.0 Mini 自动整理本场长期记忆，并提供幂等的手动整理/失败重试按钮；
- 直播运行期间分别调整 TTS 输出音量和点唱输出音量。点唱主音量与说话时的自动压低增益相互独立。
- 观察 Nyx 当前舞台发言权与自主性，暂停或恢复新的自主节拍，并在危险时紧急结束运行；
- 提交明确标记为“外部建议”的灵感。建议进入审计日志，但 Nyx 可以接受、改写或忽略，
  不会被伪装成她自己的选题决定。

控制台与直播进程之间仅使用 `127.0.0.1` 上的临时端口通信，不对局域网开放。

当前运行链路为：

```text
Bilibili / 终端弹幕 / 本地操作员事件
    ↓ PolicyGate → append-only EventLog → StateReducer
带 revision 的 StageState
    ↓ 低频 Nyx Executive（自主关注、选题、等待或转场）
StageProposal（TTL / expected_revision / 动机 / 退出条件）
    ↓ 同一个一次流式 Actor，不做第二次回复排序
Doubao / 模拟流式 LLM
    ↓ 句首动作标记
Aliyun CosyVoice / Kokoro / Local CosyVoice / ElevenLabs / 模拟 TTS
    ↓ PCM 音频 + 动作元数据
本地播放 + VTube Studio 或模拟控制器
```

### Nyx 自主主持模式

自主主持默认需要显式开启，避免第一次部署时意外产生额外云端规划与 TTS 费用：

```dotenv
NYX_AUTONOMY_ENABLED=1
NYX_AUTONOMY_IDLE_AFTER_SECONDS=20
NYX_AUTONOMY_MIN_INTERVAL_SECONDS=45
NYX_AUTONOMY_MAX_TURNS_PER_HOUR=12
NYX_AUTONOMY_MAX_CONSECUTIVE_TURNS=2
```

也可以在开播后从“Nyx 自主性与安全接管”面板开启或暂停，无需重启。角色 profile 的
`autonomy.audience_mode` 默认使用 `hybrid`：空闲时弹幕直接进入同一条 Actor 流式通道，
无需等待下一次 Executive beat；Executive 仍会把它作为现场证据，用于自主决定后续话题走向。
自主发言期间的新弹幕会请求在完整句边界收束，尚未开口的自主 beat 会被取消。
`stage` 保留为只观察、不逐条回复的实验模式，`direct` 保留旧的一问一答兼容模式；
Nyx Executive 从人格、开放线程和最近舞台事件中自行决定是否开口及聊天走向。需要回退到
旧的一问一答行为时，可在 profile 中显式设置为 `direct`。本地只负责事件版本、TTL、来源、
资源冲突和安全边界，不使用关键词替 Nyx 选择话题。

“冻结新节拍”只阻止后续自主提案，不会伪装成选题；“交还 Nyx”恢复空闲发言权；
“紧急停止”写入紧急事件后取消直播主任务。已接受舞台事实和所有接受/拒绝决定分别写入：

- `output/logs/stage_events.jsonl`
- `output/logs/stage_decisions.jsonl`

`StageState` 可以从事件日志确定性重建；TopicGraph 会按角色 profile 从多场事件中恢复，
没有有效 `session.started → profile_id` 绑定的旧记录不会跨场继承，也不会串入其他角色。
Actor 只收到去除场次 ID 等本地身份字段后的紧凑状态。

自主主持开启后，Nyx 会把连续发言组织为可回放的节目段落，而不是孤立自言自语。当前 NO.2
profile 使用面向零观众试播的 6 秒空闲、18 秒最短间隔和最多 6 个连续节拍；这些值会增加云端
规划与 TTS 消耗，应在首次试播后按实际成本调整。段落状态、观看承诺和随机进入提示会显示在
控制台，同时写入：

- `output/show_card.txt`：在 OBS 文本源中启用“从文件读取”即可显示；
- `output/show_card.json`：供后续自定义叠层使用。

场后可运行：

```powershell
python scripts/analyze_solo_show.py output/logs/stage_events.jsonl
```

报告会检查未收束段落、弹幕到 Actor/首音频延迟、回复覆盖率、供应商截断、内部标记泄露、
话题重开、阶段违规、重复度、候选切片和人工干预。完整
协议及真实验收边界见 [Solo Show Loop](design/solo-show-loop.md)。

项目还包含 SQLite 长期记忆、模型级 VTS 动作映射、自然待机动作和本地/服务化 TTS 测试工具。

## 目录结构

```text
src/ai_vtuber/
├── chat_input.py       弹幕接口、终端输入、Bilibili 输入和过滤
├── platforms.py        平台级配置模型
├── llm_engine_core.py  模拟 LLM、Doubao Responses 流式接口
├── tts_engine.py       CosyVoice、Kokoro、模拟 TTS 与服务客户端
├── vts_controller.py   VTube Studio 连接、热键、嘴型和自然运动
├── action_markers.py   动作标记解析、模型能力过滤、动作清理
├── audio_player.py     Windows 音频播放与流式播放
├── memory.py           UID 场次消息、长期记忆快照、召回与事务提交
├── memory_maintenance.py  Doubao 2.0 Mini 场次后记忆整理
├── runtime.py        可安装的直播工作进程装配入口
├── live_console.py   Qt Quick 控制台后端与工作进程管理
├── tts_factory.py    TTS 提供方的显式选择与校验
├── viewer_welcome.py 进房欢迎语聚合、限流与模板
├── welcome_audio_cache.py 欢迎语固定片段和动态片段缓存
├── pipeline.py         弹幕到语音、动作和记忆的总编排
├── singing_input.py    点唱弹幕解析
├── singing_catalog.py  音色配置与本地成品曲库查询
├── singing_controller.py 直播本地点唱队列（不执行合成）
├── singing_engine.py   仅供离线批量脚本使用的 MSST/DDSP 引擎
├── song_mixer.py       离线人声和伴奏混音
├── config.py           .env 和模型配置读取
└── logging.py          日志配置

data/
├── platforms/README.md           B 站配置说明；真实配置不进入 Git
├── singing/README.md             私有曲库和音色配置说明
└── vts_models/README.md          私有 Live2D 配置说明

scripts/
├── run_live_console.py          nyx-live 的源码检出兼容入口
├── run_interactive_live.py       nyx-live-worker 的源码检出兼容入口
├── run_memory_maintenance.py     nyx-memory 的源码检出兼容入口
├── preview_viewer_welcome.py     欢迎语缓存构建与真实链路试看
├── batch_synthesize_songs.py     本地歌曲离线批量合成
├── run_tts_service.py            本地 CosyVoice 常驻服务
├── list_audio_devices.py         查看 Windows 音频设备
├── download_cosyvoice_models.py  下载本地 CosyVoice 模型
└── enroll_aliyun_voice.py        阿里云音色创建辅助脚本

docs/
├── design/prompt-cache-memory.md 显式缓存与场次记忆当前实现
├── reports/ark-prefix-cache-acceptance-2026-07-25.md 真实缓存验收与费用
└── guides/lipsync.md             嘴型同步说明

tools/
├── render_console_screenshot.py  使用合成角色渲染当前控制台截图
└── acceptance/                   需要显式凭据的人工验收工具
```

## 环境准备

推荐使用 Python 3.10。先创建 `.env`：

```powershell
Copy-Item .env.example .env
```

然后按实际使用的功能安装依赖：

```powershell
python -m pip install -e .
python -m pip install -e ".[vts]"
```

阿里云 CosyVoice：

```powershell
python -m pip install "dashscope>=1.26.4"
```

本地 Kokoro 或音频播放：

```powershell
python -m pip install -r requirements-local-tts.txt
```

本地 CosyVoice 还需要 `requirements-cosyvoice.txt` 以及已经下载的模型和 `.deps/CosyVoice` 运行库。

## 配置

推荐从直播控制台右上角的“API 设置”填写凭据。密钥输入框默认隐藏内容，保存后只写入本机 `.env`；以后需要更换账号时，输入新 Key 即可覆盖，留空则保留已经保存的值。“一键开播”会检查当前 LLM、TTS 和记忆维护链路真正需要的凭据，缺失时自动打开设置窗口。

设置窗口包含：

- `ARK_API_KEY`：豆包主回复模型使用；
- `DASHSCOPE_API_KEY`：阿里云 CosyVoice TTS 使用；
- `MEMORY_LLM_API_KEY`：可选的独立记忆模型 Key，留空时使用 `ARK_API_KEY`；
- 方舟 API 地址和记忆模型 ID。记忆模型必须已经在对应方舟账号中开通；服务返回 `ModelNotOpen` 或 `AccessDenied` 时，应开通该模型或改成该账号已有权限的模型 ID。

也可以继续直接编辑 `.env`：

```dotenv
LLM_PROVIDER=doubao
ARK_API_KEY=你的豆包密钥
ARK_MODEL=doubao-seed-2-0-lite-260428
ARK_PREFIX_CACHE_MAX_SECONDS=43200

MEMORY_LLM_MODEL=doubao-seed-2-0-mini-260428
MEMORY_LLM_THINKING=disabled
MEMORY_AUTO_MAINTAIN=1
# 最近 24 小时跨场次对话上限；控制台可在开播前设置 2-10 组
MEMORY_RECENT_DIALOGUE_TURNS=2
MEMORY_RECALL_LIMIT=5

TTS_PROVIDER=aliyun_dashscope
DASHSCOPE_API_KEY=你的阿里云密钥
ALIYUN_COSYVOICE_MODEL=cosyvoice-v3-flash
ALIYUN_COSYVOICE_VOICE=longfeifei_v3

CHAT_INPUT_PROVIDER=terminal
BILIBILI_ROOM_ID=0
# 可留空；开播时会校验登录，缺失或过期则在控制台显示扫码二维码。
BILIBILI_SESSDATA=
BILIBILI_CONFIG_PATH=data/platforms/bilibili.json

VTS_PROVIDER=pyvts
VTS_EXECUTABLE=你的/VTube Studio.exe
VTS_MODEL_DIR=你的/Live2DModels/角色目录
VTS_MODEL_SETTINGS_DIR=data/vts_models
AUDIO_OUTPUT_DEVICE=7
```

密钥、直播间号、本机路径和角色私有配置只放在 `.env` 或被 Git 忽略的 `data/`
私有文件中。控制台和运行日志不会显示已保存的密钥。`AUDIO_OUTPUT_DEVICE` 使用已经
验证的设备编号，不需要改成设备名称。

### 主模型显式前缀缓存

开播时，程序创建一个只包含 `character_prompt + 固定回复规则 + 紧凑字段协议 + 动作协议`
的角色
前缀根。每条普通弹幕都以这个根作为 `previous_response_id`，同时只发送当前 UID 的
动态 JSON。动态字段为 `n`（昵称）、`h`（24 小时对话）、`m`（长期记忆）、`s`
（非空公开状态）、`q`（当前弹幕）；平台、UID、房间只在本地完成隔离，不发送给模型。
任何弹幕回复 ID 都不会成为下一条弹幕的父节点。

缓存创建失败时，程序拒绝普通弹幕请求，不会退回到每条消息重发完整人设。点击结束
直播后会立即删除缓存；主进程异常时控制台会补偿删除，`ARK_PREFIX_CACHE_MAX_SECONDS`
只是最后的到期安全上限。当前实现、费用边界和真实 10 条弹幕验收见：

- [显式角色前缀缓存与场次记忆](design/prompt-cache-memory.md)
- [方舟显式前缀缓存验收报告](reports/ark-prefix-cache-acceptance-2026-07-25.md)
- [直播缓存与记忆流程图](design/cache-memory-flow.md)

### Bilibili 配置

平台过滤规则位于 [data/platforms/bilibili.json](../data/platforms/bilibili.json)，包括系统通知、重复弹幕、队列上限和最低消息间隔。过滤发生在进入 LLM 之前，因此被过滤的消息不会消耗 LLM、TTS 或 VTS 资源。

控制台顶部的“欢迎配置”会打开独立、可自由移动的窗口，可启用进房欢迎，并调整合并等待时间、每分钟欢迎上限和最多五个欢迎语版本。非空版本会随机播放且不会连续重复；`{name}`、`{greeting}`、`{count}` 分别代表昵称、自动区分新客/回访的问候和本批人数。设置可以在直播中保存并即时生效，不需要重启弹幕、LLM 或 TTS。

未开播时可以填写测试昵称并点击“实际试看”，程序会使用正式 TTS、音频输出和 `warm.greet.medium` VTS 动作链路播放一次随机欢迎语。保存启用的配置后，会按照标点把模板拆成自然短句，并立即预生成不含昵称或人数的固定语音；昵称、人数等动态短句只在首次出现时提交 TTS，生成后同样写入本机 `output/welcome_cache/`。相同音色和相同短句以后直接读取本地 WAV，切换 TTS 模型、音色或提示音频时会进入不同缓存目录，避免复用错误声音。无法安全组合缓存片段时会退回整句 TTS，并缓存该完整结果。

程序接收 Bilibili 进房事件后，会将短时间内进入的观众合并欢迎；同一 UID 默认 30 分钟内只欢迎一次，并排除主播本人。欢迎语直接进入现有 TTS 与 `warm.greet.medium` 动作链路，不调用 LLM，也不会写入弹幕对话或长期记忆。若本机记忆库已有该 UID 的历史对话，`{greeting}` 会生成“欢迎回来”；唱歌期间收到的进房事件会推迟到歌曲结束后统一处理。

配置保存在本机 `.env` 的 `BILIBILI_WELCOME_ENABLED`、`BILIBILI_WELCOME_BATCH_SECONDS`、`BILIBILI_WELCOME_MAX_PER_MINUTE` 和 `BILIBILI_WELCOME_TEMPLATES_JSON`；UID 冷却时间位于平台配置的 `welcome_uid_cooldown_seconds`。Bilibili 只会推送平台实际产生的进房事件，因此无法保证识别每一个静默进入或被平台合并、限流的观众。

开播连接弹幕前会调用 Bilibili 登录状态接口。`BILIBILI_SESSDATA` 为空或失效时，控制台会显示二维码；使用 Bilibili 手机客户端扫码并确认后，新的 `SESSDATA` 会写回本机 `.env`，随后才建立 `blivedm` 连接。Cookie 内容不会写入日志。

未来接入其他平台时，新增 `ChatInput` 实现和 `data/platforms/<platform>.json`，主流程不需要改动。

### VTS 模型配置

每个 Live2D 模型使用一个本机私有 JSON。角色配置、动作素材、人设正文和 Live2D 模型
均不提交到 Git；字段和目录约定见 [VTS 私有配置说明](../data/vts_models/README.md)。配置包括：

- `hotkeys`：动作 ID 到 VTS 热键名称的映射；
- `action_registry`：原子动作、语义 Macro 与参数曲线的模型级文件；
- `idle_performance`：无消息时使用的表情池、身体曲线池、抽取权重、组合概率、
  随机幅度、随机间隔和重复抑制；
- `idle_actions` / `idle_recent_window`：旧角色配置的兼容回退，新配置优先使用
  `idle_performance`。

角色使用固定规模的 `<ACT:emotion.intent.intensity[.style]>` 情绪协议和
`<MOTION:motion.intensity>` 可见身体动作协议。两个标记可附着于同一句并组合执行，
也可随不同短语分阶段变化。LLM 只收到受限词表和语义规则，不会收到完整 Atom、Macro、
VTS 热键、曲线或参数列表；本地仅把已验证、且当前 VTS 实际可用的坐标解析为预制动作，
因此动作库扩容不会线性增加提示词 token。具体动作储备和验收文档与角色配置一同保留
在本机，不进入 Git。

角色专属的表情安装、动作审计和视觉验收工具包含私有模型名称及资产映射，因此与私有
配置一起保留在本机，不上传 GitHub。

控制台顶部的“动作配置”会打开一个独立、可自由移动的调试窗口。窗口直接读取当前角色
的同一份动作注册表，可搜索和演示表情热键、参数曲线、ACT 语义层、MOTION 身体动作、
固定组合及自然摆动。曲线图支持拖动关键帧，并可调整时长、动作大小、VTS 输入上下限、
缓动方式与优先级；待机页可调整头部、身体、呼吸和混合权重。顶部组合试演器可以把任意
合法 ACT 与 MOTION 坐标一起发送给正在运行的 VTube Studio。

AI 可调用的表情也使用独立编辑页，而不是只保留一个热键名称。每个表情都可调整实际
`.exp3.json` 参数值、整体强度、数值上下限、VTS 原生淡入淡出时间、保持、冷却、优先级
和 1–6 次完整重复，并可逐项查看参数 ID 与 Blend 模式。VTS 公共 API 没有表情权重或
自定义缓动接口，因此界面明确显示“VTS 原生”曲线，不提供无法生效的伪缓动选项。调节值
保存在角色私有 `expression_tuning.json`；演示或下次开播前才安全生成模型表情文件，
并首次保留 `.ai-vtuner.bak` 原始备份。

配置器在内存中保留未保存草稿，点击“演示”时直接使用草稿，不要求先改磁盘。点击“保存”
后才校验引用、时间顺序和值域并原子替换对应私有 JSON；上一个磁盘版本保留为同目录
`.bak`。曲线画布按照运行时相同的缓动函数密集采样，因此切换线性、柔滑、渐入或渐出
会立即改变可视曲线；动作大小和输入范围造成的缩放、截断也会同步显示。存在未保存草稿
时，关闭按钮和 Alt+F4 都会要求选择“保存并关闭、放弃或取消”。直播过程中会禁用新的
VTS 演示连接，避免调试连接与直播动作链争用模型状态。

“无消息自娱自乐”页将空闲表情和身体动作分成两个加权池。每个空闲节拍可只执行表情、
只执行参数曲线或将二者组合，并在配置范围内随机改变曲线幅度与下一次触发间隔。最近使用
过的表情和动作分别去重；表情次数可设为 1–4，身体动作次数可设为 1–6，表情会完成
“出现、保持、关闭”后再重复，曲线会播放完毕后再启动下一次。观众消息、唱歌或正在回复
时不会触发，观众消息到达后会终止尚未开始的重复并先清理空闲表情和曲线，再进入正常
回复链路。该功能完全在本地运行，不调用 LLM 或 TTS。

## 启动和测试

### 本地终端直播测试

启动 VTube Studio 并打开 API 后：

```powershell
python scripts/run_interactive_live.py
```

输入弹幕，输入 `/quit` 退出。当前主入口支持终端和 B 站：

```dotenv
CHAT_INPUT_PROVIDER=terminal
```

或：

```dotenv
CHAT_INPUT_PROVIDER=bilibili
```

### TTS 常驻服务

需要低延迟本地 CosyVoice 时，先启动服务：

```powershell
python scripts/run_tts_service.py
```

另开终端运行主程序，并设置：

```dotenv
TTS_PROVIDER=cosyvoice_service
TTS_SERVICE_HOST=127.0.0.1
TTS_SERVICE_PORT=8765
```

### 音频设备检查

```powershell
python scripts/list_audio_devices.py
```

## 动作和嘴型同步

LLM 使用动作标记，例如：

```text
<ACT:shy.deny.medium>才、才没有特意打扮给你看呢。
<ACT:warm.thank.low>谢谢你愿意一直陪着我。
<ACT:happy.accept.medium><MOTION:nod.high>嗯嗯！你看我这样用力点头够明显吗？
```

标记会被移出语音文本，并绑定到对应句子的第一个 TTS 音频块。本地不会以中文关键词
强制匹配动作；LLM 要结合最终台词、否定、反话和上下文决定情绪与身体动作。同一句的
ACT 与 MOTION 会先合并，显式 MOTION 覆盖 ACT 中同运动通道的泛化动作，但保留其他
表情步骤。未映射、未验收或不可用的动作会直接忽略，绝不随机替换。

嘴型不依赖外部虚拟音频软件，程序根据实际播放的 PCM 音频计算音量包络，并通过 VTS 自定义参数 `AIMouthOpen` 注入。自然头部和身体运动使用 `AIHeadX/Y/Z`、`AIBodyX/Y/Z`、`AIBreath` 参数。

回答播放完毕后，持续表情默认延迟 2 秒做定向关闭；同一通道的新表情会定向替换旧表情，不会对每次回复执行全局清除。

配饰和节目模式不由 LLM 或 B 站弹幕控制。需要时只能由本机终端操作员使用严格命令，例如 `/prop glasses on`、`/prop glasses off`、`/mode asmr enter`；未登记或非 `explicit_only` 的项目会被拒绝。

## 记忆系统

记忆系统只保留一条运行路线：

1. 直播期间按 Bilibili UID 持久化原始弹幕与 AI 回复；
2. 主 LLM 只接收当前角色下、当前 UID 最近 24 小时的跨场次已完成对话；上限可在
   控制台开播前设置为 2–10 组，同时召回该 UID 已确认长期记忆 Top-K；
3. 直播期间不调用记忆提取模型；
4. 下播后由独立的 `doubao-seed-2-0-mini-260428` 按观众整理整场记录；
5. 所有结果通过证据、UID、敏感信息和结构校验后，才在一个 SQLite 事务中提交；
6. 整理失败保留原始记录，控制台可手动重试；重复点击不会重复写入。

每个角色配置可以使用独立的 SQLite 文件。不要删除这些文件，除非你明确希望清空对应角色的场次记录和长期记忆。

提示词缓存、观众级记忆隔离、场次快照和停播后记忆整理的当前实现见
[提示词缓存与场次记忆当前实现说明](design/prompt-cache-memory.md)。

## 推流前检查清单

1. VTube Studio 已启动，API 已开启，插件已授权。
2. 模型配置文件与当前 Live2D 模型名称一致。
3. 启动日志出现 `VTS connected and authenticated`。
4. 启动日志出现 `ACTION_REGISTRY`，并确认已启用的 Macro 数量符合预期。
5. TTS 出现 `TTS ready` 或 `DashScope TTS persistent connection warmed up`。
6. 终端发送一条短弹幕，确认音频、嘴型和动作同步。
7. 再切换 `CHAT_INPUT_PROVIDER=bilibili` 进行真实弹幕测试。

推流前建议先使用短句测试，不要直接发送长文，以便快速确认 LLM、TTS、音频、嘴型和动作链路。
## 直播点唱与本地曲库

直播点唱完全使用已经准备好的本地音源，不会联网下载，也不会在收到弹幕后运行 MSST 或 DDSP。点唱消息仍会绕过普通 LLM 对话链路：

```text
点唱 歌曲名称
点唱 歌曲名称 音色显示名
点唱 歌曲名称 音色别名
```

不写音色时使用 `data/singing/config.json` 的 `default_voice_id`。曲库目录结构如下：

```text
output/singing/
├── voice_a/
│   ├── 原歌曲名.wav
│   └── 另一首歌.flac
└── 其他音色目录/
    └── 原歌曲名.wav
```

直播通过“音色配置中的 `library_directory` + 文件原名”精确查找歌曲。例如：

```text
output/singing/voice_a/示例歌曲.wav
```

对应弹幕为 `点唱 示例歌曲` 或 `点唱 示例歌曲 音色显示名`。支持 `wav`、`flac`、
`ogg`、`mp3`；同名多格式同时存在时，按照本机私有 `data/singing/config.json` 中
`library.extensions` 的顺序选择。点唱回复在任何情况下都不会播报音色版本；曲库没有
对应文件时，会播报“歌曲名暂时还没有学会，换一首吧”，且不会启动合成任务。

`点歌`、`置顶点歌`、`插队点歌`、`立即点歌`、`撤回`、`切歌`和`跳过`完全交给独立点歌机处理，AI VTuber会静默忽略，不会提交给点唱队列或LLM。

歌曲播放期间仍会处理弹幕。准备回复时，歌曲会按 `runtime.duck_fade_seconds` 在 1 秒内平滑降至 `runtime.duck_volume`（默认 5%）；回复完成后再平滑恢复。

使用独立运行的 BiliNCM 点歌机时，保持网易云客户端和点歌机开启。点唱开场白开始前，程序会通过 `runtime.external_music.bili_ncm_url` 读取 BiliNCM 当前配置的网易云 CDP 端口（例如 `9223`），再以客户端身份连接该端口并直接暂停网易云播放器；点唱结束或播放失败后恢复。AI Vtuber 不会监听该端口，也不会启动或重启网易云，因此不会与点歌机争抢端口。只有由点唱流程暂停的歌曲才会恢复，原本已经暂停的网易云不会被误播放。需要临时关闭此联动时，将 `runtime.external_music.enabled` 设为 `false`。

### 离线批量合成

MSST 和 DDSP 仅供手动离线批量处理。脚本只接受本地文件，不包含 URL、搜索或下载能力：

```powershell
# 多个文件使用默认音色
python scripts/batch_synthesize_songs.py "D:\Music\歌曲A.mp3" "D:\Music\歌曲B.wav"

# 扫描目录并指定音色
python scripts/batch_synthesize_songs.py --input-dir "D:\Music" --voice "音色显示名"

# 同时为多个音色生成，允许覆盖已有成品
python scripts/batch_synthesize_songs.py --input-dir "D:\Music" --voice "音色A" --voice "音色B" --overwrite
```

合成结果自动写入：

```text
output/singing/<音色配置的 library_directory>/<输入文件原名>.wav
```

脚本使用临时工作目录保存 MSST stems、DDSP 人声和混音中间文件，成功或失败后都会自动删除；DDSP 本次新建的 F0 缓存也会定向清理。已有成品默认不会覆盖，需显式添加 `--overwrite`。

每个音色继续使用独立的本机私有 DDSP 配置。增加音色时创建新的
`data/singing/voices/<voice_id>.json`，修改 `voice_id`、`library_directory`、模型和
参数，再把路径加入中央配置的 `voice_configs`。音色配置和模型权重不进入 Git。

安装本地播放依赖：

```powershell
python -m pip install -e ".[audio]"
```

`.env` 可用 `SINGING_ENABLED=0` 关闭直播点唱，或用 `SINGING_CONFIG_PATH` 指向另一份配置。
