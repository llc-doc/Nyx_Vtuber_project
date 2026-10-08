# Nyx Live 项目全景与接手指南

> 状态快照：2026-10-09（Australia/Sydney）
>
> 代码基线：预发布版本 `0.6.0a1`，包含迈向 1.0 的首批基础能力，但不代表 1.0 已完成。
>
> 本文目标：让第一次接触仓库的人在 30 分钟内建立正确心智模型，并能安全运行模拟链路、定位代码、开始开发。

## 1. 一句话认识项目

Nyx Live 是一个面向 Windows、Bilibili、VTube Studio 的 **流式 AI VTuber 直播运行时**。它把弹幕、LLM、TTS、Live2D 动作、长期记忆、点唱和运营控制台组合为一条可中断、可观测、可审计的直播链路。

它不是“收到消息后调用一次聊天模型”的示例。项目最重要的工程约束是：

- 同一条回复只经过一次流式 Actor 调用；
- 文本、TTS 音频、表情和身体动作共用同一时间线；
- 私有角色资产、密钥、观众记忆和公开代码严格分离；
- LLM 只表达受限语义意图，本地代码决定是否允许并如何执行；
- 操作员始终可以暂停自主性、接管或紧急停止；
- 已接受事件和策略决定能够写入日志并重放。

## 2. 当前项目处于什么阶段

### 2.1 已发布基线：0.5.0

`0.5.0` 是前一稳定基线，已经具备：

- PySide6 + QML 运营控制台；
- Terminal / Bilibili 弹幕输入；
- Simulated / Doubao 流式 LLM；
- 多种 TTS 后端及模拟后端；
- VTube Studio 控制、嘴型、待机动作和语义动作；
- UID 隔离的 SQLite 场次与长期记忆；
- 欢迎语、导演指令、本地点唱和输出留存；
- 显式角色前缀缓存及安全清理。

### 2.2 当前预发布态：1.0 基础闭环已进入代码，但尚未达到正式 1.0

`0.6.0a1` 用于公开当前可测试的开发快照。以下能力应称为“预发布实现”，不能称为已经发布的 1.0：

| 能力 | 当前判断 | 代码位置 | 仍缺什么 |
|---|---|---|---|
| Live OS / 舞台状态 | 首版已实现 | `stage_runtime.py` | 崩溃恢复、长时间压测、完整时间线 UI |
| Nyx 自主主持 | 可运行闭环 | `nyx_executive.py`、`pipeline.py` | 真实录播盲测、成本与内容质量验收 |
| 弹幕混合快通道 | 已实现 | `pipeline.py` | 不同活跃度直播的实测参数 |
| 人格与跨场话题投影 | 数据边界已实现 | `character_cognition.py` | 自动反思、证据晋升、回滚 UI |
| Solo Show 节目段落 | 0.3 代码已实现 | `stage_runtime.py`、`analyze_solo_show.py` | 招牌节目内容与真实发布验收 |
| Motion Deck | 0.1 独立应用已实现 | `motion_deck/` | 真实模型、第二模型、朋友试用和录屏验收 |
| ASR、视觉、游戏、多角色 | 未进入 1.0 必需范围 | 仅路线规划 | 归入 1.x，不能误报为已有能力 |

判断项目状态时，以“代码 + 自动测试 + 真实设备/直播验收”三层证据为准。文档中的目标不等于已经实现，自动测试通过也不等于真实 Live2D、音频设备或云服务已经验收。

## 3. 最重要的系统心智模型

```mermaid
flowchart LR
    UI["运营控制台\nlive_console + QML"] -->|本机控制协议| RT["runtime.py\n依赖装配"]
    CHAT["Terminal / Bilibili"] --> PIPE["pipeline.py\n实时总编排"]
    RT --> PIPE
    PIPE --> MEM[("SQLite memory")]
    PIPE --> LLM["Simulated / Doubao LLM"]
    LLM --> PARSE["ACT / MOTION 解析"]
    PARSE --> TTS["流式 TTS"]
    PARSE --> REG["本地动作注册表"]
    TTS --> AUDIO["音频播放 + 嘴型"]
    REG --> VTS["VTube Studio"]
    AUDIO --> VTS
    EXEC["Nyx Executive"] --> STAGE["StageRuntime\n事件 + 策略 + 状态"]
    STAGE --> PIPE
    DECK["Motion Deck\n独立本机服务"] -.可选.-> PIPE
```

请牢牢记住四个边界：

1. `runtime.py` 负责“把什么实现装起来”，不负责直播业务调度。
2. `pipeline.py` 是实时主循环，负责队列、抢占、音频、动作、歌曲、记忆和清理。
3. `StageRuntime` 只接受事件、执行确定性策略并归约状态；LLM 提案不能直接变成舞台事实。
4. QML 控制台是控制面，真正的直播逻辑运行在 worker 中。

## 4. 仓库结构

```text
AI_Vtuber_project/
├── src/ai_vtuber/       主运行包，产品逻辑应优先放这里
├── tests/               主项目自动回归测试，全部使用合成或模拟依赖
├── motion_deck/         独立的动作编排桌面应用与本机服务
├── docs/                架构、配置、操作、设计、验收报告
├── data/                可公开策略，以及被忽略的私有配置/数据库入口
├── examples/            不含真实身份和资产的示例配置
├── scripts/             兼容入口、维护和显式操作工具
├── tools/               发布审计、验收与截图工具
├── models/              本地模型目录，不应作为普通源码理解
├── pretrained_models/   下载的大模型权重
├── output/              运行日志、音频、舞台事件和 OBS 输出
├── .deps/               第三方本地运行库
├── .env.example         可提交的配置字段模板
├── .env                 本机密钥和运行配置，禁止提交
├── pyproject.toml       主依赖、包元数据和命令入口
└── start_nyx_live.cmd   Windows 一键控制台入口
```

`DDSP-barbara-6.2/`、`MSST-GUI-1.4.0/`、模型权重和输出目录属于重型或生成资产，不是理解主运行时的起点。

## 5. 启动链路

### 5.1 控制台启动

```text
start_nyx_live.cmd
  -> 选择 NYX_PYTHON / .venv / Conda ai_vtuber / py / python
  -> ai_vtuber.live_console:main
  -> LiveConsole.qml
  -> 用户点击“一键开播”
  -> 启动 ai_vtuber.runtime:run worker
```

控制台负责编辑本机配置、展示诊断、启动/停止 worker、发送导演或舞台控制命令。它不会替代 worker 内的业务逻辑。

### 5.2 Worker 启动

`runtime.py` 的顺序具有实际意义：

1. 读取 `.env` 并生成 `Settings`；
2. 选择 LLM 与 VTS provider，未知 provider 直接报错；
3. 载入当前 Live2D 模型的私有 profile、动作注册表和角色 constitution；
4. 创建 TTS、音频播放器、SQLite 记忆、欢迎缓存和控制服务器；
5. TTS 预热；
6. 可选装配点唱、外部音乐、Bilibili 和 Motion Deck；
7. 创建记忆 session 与 `StageRuntime`；
8. 写入 `session.started` 与操作员直播契约；
9. 创建 `NyxExecutive` 和 `VtuberPipeline`；
10. 进入 `pipeline.run()`；
11. 下播时记录结束事件，关闭控制器与输入，结束记忆 session，并按配置执行场后记忆维护。

### 5.3 实时主循环

`pipeline.py` 同时管理以下事件源：

- 新弹幕与进房事件；
- 操作员导演指令；
- Nyx Executive 自主 beat；
- 点唱任务；
- 待机表演；
- Motion Deck 播放事件；
- 当前歌曲或语音播放完成事件。

它使用异步任务等待第一个就绪事件。观众弹幕可以在句子边界抢占自主发言；取消不仅停止播放，也会取消未完成的 TTS/供应商任务，避免旧音频泄漏到下一条回复。

## 6. 核心业务流

### 6.1 观众回复

```text
平台事件
 -> 过滤 / 去重 / 限流
 -> 写入 audience.message 舞台事实
 -> 查询当前 profile + 当前 UID 的近期对话和长期记忆
 -> 单次流式 Actor 请求
 -> 增量解析 ACT / MOTION 标记
 -> 只把干净文本送入 TTS
 -> 同一句首块触发已验证动作
 -> 播放 PCM 并驱动嘴型
 -> 完成后持久化回复与舞台事实
```

Doubao 路径使用一个稳定角色前缀根；各 UID 共享固定前缀带来的缓存收益，但不共享彼此的对话链。动态上下文来自本地 SQLite，而不是把上一条观众回复 ID 串成全局聊天链。

### 6.2 Nyx 自主主持

自主模式默认关闭，避免首次部署意外产生云端规划和语音费用。开启后：

1. `NyxExecutive` 根据 constitution、TopicGraph、舞台状态和近期事件生成紧凑提案；
2. `PolicyGate` 校验 revision、TTL、来源、事实锚点、段落动作和安全状态；
3. 被接受的提案进入 Actor，但此时仍是临时路线；
4. 只有实际播完的 beat 才提交 Topic、段落进度和 payoff；
5. 被观众抢占或失败的 beat 记录为中断，不伪装成已完成事实。

默认 `hybrid` 模式让观众消息直接走 Actor 快通道，Executive 保留之后的话题方向权。`stage` 用于只观察实验，`direct` 是旧的一问一答兼容模式。

### 6.3 动作与嘴型

模型只可输出受限坐标：

```text
<ACT:emotion.intent.intensity[.style]>
<MOTION:motion.intensity>
```

`action_markers.py` 负责解析并从口播中移除标记；`action_registry.py` 把语义坐标映射为当前模型 profile 中已验收的 atom、macro 或曲线；`vts_controller.py` 才真正执行热键、表情和参数曲线。未映射、未验收或不兼容的动作会被忽略，不会随机替换。

嘴型来自播放中的 PCM 音量包络，不依赖 LLM 生成口型参数。

### 6.4 记忆

`memory.py` 保存原始 session、消息和长期记忆快照，并按 `profile_id + platform + user_id` 隔离。直播回复只读取当前 UID 的近期上下文和已确认记忆。

`memory_maintenance.py` 是独立的场后维护链路。候选变更必须通过结构、证据、UID、敏感信息和置信度检查，并在一个事务中提交。主回复模型的前缀缓存与记忆维护是两套独立机制。

### 6.5 点唱与外部音乐

直播期间只播放已经准备好的本地成品，不下载、不训练、不实时做人声分离。`singing_engine.py` 和 `song_mixer.py` 属于离线制作工具；直播队列由 `singing_controller.py` 管理。说话时可压低歌曲音量，结束后恢复。

### 6.6 Motion Deck

`motion_deck/` 是独立 Python 包和桌面应用，提供动作录制、分轨混合、处理、profile、全局热键以及只监听本机的 HTTP 服务。Nyx 通过 `motion_deck_client.py` 自动发现本次启动的回环地址与随机令牌。

Motion Deck 默认关闭。不可用时，主直播应安全降级，而不是阻断聊天与语音。不要把它和 `vts_controller.py` 混为一体：前者是可选的作者动作服务，后者是主运行时的 VTS 执行适配器。

## 7. 模块索引

| 领域 | 主要文件 | 阅读重点 |
|---|---|---|
| 入口与装配 | `__main__.py`、`runtime.py`、`paths.py` | provider 选择、生命周期、资源清理 |
| 运营控制 | `live_console.py`、`runtime_control.py`、`ui/*.qml` | 本机控制协议、配置保存、进程管理 |
| 实时编排 | `pipeline.py` | 事件竞争、抢占、流式分段、清理 |
| 舞台与自主性 | `stage_runtime.py`、`nyx_executive.py` | event、reducer、policy、proposal |
| 人格演化 | `character_cognition.py` | constitution、self model、TopicGraph 投影 |
| 输入平台 | `chat_input.py`、`platforms.py`、`bilibili_auth.py` | 规范化事件、登录、过滤、限流 |
| LLM | `llm_engine_core.py` | 前缀缓存、Actor 流、Executive 合同、usage |
| TTS/音频 | `tts_engine.py`、`tts_factory.py`、`audio_player.py` | 显式后端、流式 PCM、取消、设备 |
| Live2D/动作 | `vts_controller.py`、`action_*`、`expression_tuning.py` | fail-closed 语义动作和模型级资产 |
| 记忆 | `memory.py`、`memory_maintenance.py`、`memory_cli.py` | UID 隔离、事务、幂等重试 |
| 欢迎 | `viewer_welcome.py`、`welcome_audio_cache.py` | 聚合、限流、固定/动态片段缓存 |
| 待机 | `idle_performance.py` | 本地随机表演，不承担语义理解 |
| 点唱 | `singing_*`、`song_mixer.py`、`external_music.py` | 直播播放与离线生产边界 |
| 输出 | `output_storage.py`、`logging.py` | 文件落盘、日志与诊断 |
| Motion Deck 接口 | `motion_deck_client.py` | 自动发现、认证和安全降级 |

## 8. 配置与依赖

### 8.1 Provider 矩阵

| 配置 | 支持值 | 新人建议 |
|---|---|---|
| `CHAT_INPUT_PROVIDER` | `terminal`、`bilibili` | 先用 `terminal` |
| `LLM_PROVIDER` | `simulated`、`doubao` | 先用 `simulated` |
| `TTS_PROVIDER` | `simulated`、`aliyun_dashscope`、`cosyvoice_service`、`cosyvoice`、`kokoro`、`elevenlabs` | 先用 `simulated` |
| `VTS_PROVIDER` | `simulated`、`pyvts` | 先用 `simulated` |

未知 provider 会明确报错，不会静默切换到另一个付费或本地实现。

### 8.2 Python 与安装组合

主包声明支持 Python 3.10–3.12，项目推荐 3.10。依赖按功能拆为 extras：

- `ui`：PySide6 / Qt Quick；
- `vts`：pyvts；
- `bilibili`：blivedm、aiohttp、二维码与压缩支持；
- `aliyun`：DashScope；
- `audio`：sounddevice、soundfile；
- `local-tts`：Kokoro ONNX 与 GPU runtime；
- `dev`：pytest、coverage、Ruff、build 和无头 Qt 测试。

本地 CosyVoice 有独立的 Python/PyTorch/NumPy 约束，使用 `environment-cosyvoice.yml`，不要硬塞进 Kokoro 或主 UI 环境。

### 8.3 私有数据边界

以下内容禁止进入公开 Git：

- `.env` 与 API Key、Cookie；
- Live2D 模型、VTS token、模型私有 profile；
- 角色人设正文、真实音色与歌曲；
- SQLite 记忆库；
- 下载的模型权重和运行输出。

公开仓库只保留 `.env.example`、合成示例、字段说明、代码和可复验测试。

## 9. 新人最快上手路径

### 9.1 五分钟安全演示

```powershell
Set-Location E:\AI_Vtuber_project
py -3.10 -m venv .venv
.\.venv\Scripts\python -m pip install --upgrade pip
.\.venv\Scripts\python -m pip install -e ".[ui]"
Copy-Item .env.example .env
.\start_nyx_live.cmd
```

保持 `.env.example` 的四个模拟 provider，即可在没有 API Key、VTube Studio、Live2D 模型和云服务的情况下认识控制台与运行链路。

终端端到端演示：

```powershell
.\.venv\Scripts\nyx-live-worker
```

输入文本模拟弹幕，输入 `/quit` 退出。

### 9.2 当前机器已有环境

当前开发机已有名为 `ai_vtuber` 的 Conda 环境，可直接用于回归测试：

```powershell
conda run -n ai_vtuber python -m pytest -q
```

本次快照结果为 `203 passed in 22.43s`。该环境当前未安装 Ruff，因此不能把静态检查视为已验证；完整开发环境应安装 `.[dev]` 后再运行 Ruff。

### 9.3 接入真实直播的顺序

1. 安装 `.[ui,vts,bilibili,aliyun,audio]` 或实际需要的组合；
2. 准备私有 Live2D 模型 profile 和已验收动作；
3. 在控制台 API 设置中填写所选 provider 真正需要的凭据；
4. 启动 VTube Studio，加载目标模型并开启插件 API；
5. 在控制台核对角色、房间、LLM、TTS、音频设备与登录状态；
6. 点击“一键开播”，等待日志进入 `LIVE`；
7. 下播必须走“结束直播”，让缓存、音频、VTS 动作与记忆 session 正常清理。

不要从模拟测试通过直接跳到公开直播。至少先做 Terminal + 模拟、Terminal + 真实 TTS/VTS、私密或测试房间、正式直播四级验收。

## 10. 开发与验证

推荐提交前执行：

```powershell
python -m pip install -e ".[dev]"
python -m ruff check src scripts tools tests
python -m pytest -q
python -m build
python scripts/audit_git_safety.py
```

本次盘点的实际证据：

- 主项目与 Motion Deck 相关回归：`203 passed`；
- Git 安全审计：检查 182 个 Git 选中文件，无发现；
- Ruff：当前 `ai_vtuber` 环境缺少 Ruff，未执行成功；
- 真实 Bilibili、Doubao、TTS、VTube Studio 和 Motion Deck：本次未连接，不应声称已验收。

新增功能时应匹配相应层级：

| 改动 | 最少验证 |
|---|---|
| 纯 reducer / policy | 单元测试 + 确定性重放 |
| Pipeline 并发或取消 | 异步回归 + 中断/清理路径 |
| Provider | 模拟合同测试 + 显式凭据的人工验收 |
| QML | 无头测试 + 实际渲染截图检查 |
| VTS 动作 | 合成配置测试 + 目标模型实机验收 |
| 记忆写入 | UID/证据/事务/幂等测试 |
| 发布 | 全测试 + build + Git 安全审计 + 文档链接检查 |

## 11. 最近更新应该怎样理解

### 已提交历史

2026-07-25 至 2026-07-26 的提交集中完成了：

- 显式角色前缀缓存；
- 可读缓存诊断；
- 24 小时跨场对话召回；
- 动作与可见口播对齐；
- 安全的合成测试身份。

### 当前 Unreleased 变更

`CHANGELOG.md` 记录的本地开发重点是：

- Executive v3 紧凑合同和更小上下文；
- 自主段落从固定四拍扩展到最多六个实际口播 beat；
- 观众 hybrid 快通道与播放级抢占；
- 完整句口播预算、供应商结束原因审计和内部标记 fail-closed；
- 提案在实际播完前保持临时状态；
- 观众纠错/改向必须绑定真实事件锚点；
- Solo Show 的质量、重复、延迟和安全分析；
- Motion Deck 独立动作制作工具；
- 仓库元数据、CI、示例与 provider 工厂标准化。

这些更新的核心方向不是“再加几个功能按钮”，而是把 Nyx 从逐条答题器推进为可以自主组织节目、同时仍能被安全接管和审计的角色表演系统。

## 12. 当前主要风险与技术债

1. **工作区不是干净发布态。** 大量实现尚未提交，交接、回滚和版本定位风险很高。下一步应先按主题拆分提交并建立可复现 release candidate。
2. **1.0 仍缺真实验收。** 自动测试证明合同与局部逻辑，不证明长时间直播、真实模型动作、音频路由或内容质量。
3. **`pipeline.py` 很大。** 它承载关键并发状态机，重构必须优先保护抢占、取消、音频清理和事实提交顺序，不能仅按文件长度机械拆分。
4. **平台事件不完整。** Bilibili 进房事件可能被平台合并或限流，不能承诺识别全部静默观众。
5. **云端成本与配额。** 自主模式会额外使用规划和 TTS；默认关闭是正确的安全边界。
6. **私有 profile 决定动作质量。** 公共代码通过不代表某个 Live2D 模型的热键、曲线和表情已经可用。
7. **Motion Deck 的产品验收未完成。** 当前应称为“代码首版”，不能称为跨模型成熟工具。
8. **缺少当前环境的 Ruff。** 应补齐开发依赖并把 lint 纳入同一套可复现验证。

## 13. 建议的新成员阅读顺序

1. 本文：建立全局地图；
2. 根目录 `README.md`：产品定位和五分钟运行；
3. `docs/architecture.md`：边界、不变量和失败隔离；
4. `src/ai_vtuber/runtime.py`：看实际装配；
5. `src/ai_vtuber/pipeline.py` 的构造函数、`run()` 和流式分段路径；
6. `docs/configuration.md`：provider、私有资产和环境变量；
7. `docs/operator-guide.md`：真实运营流程；
8. 所负责领域的模块与测试；
9. `docs/nyx-1.0-update-goals.md`：只把它当发布合同和路线，不当当前事实；
10. `CHANGELOG.md` 与 `git status`：确认自己面对的是发布态还是本地开发态。

## 14. 适合新成员的第一个任务

不要先改真实云服务或 2000 行以上的主循环。更安全的入门顺序是：

1. 用四个模拟 provider 跑通控制台与终端链路；
2. 选一个已有测试覆盖的小模块，如欢迎语、配置解析或动作标记；
3. 读对应实现和测试，补一个边界用例；
4. 运行全量测试和 Git 安全审计；
5. 再进入 Pipeline、StageRuntime 或真实 provider。

## 15. 开发纪律

- 产品逻辑放入 `src/ai_vtuber/`，脚本保持薄包装；
- provider 必须显式选择，禁止静默降级到意外后端；
- LLM 不得直接控制任意热键、参数、文件或外部命令；
- 提案、已接受事实、已执行动作和最终播放结果必须区分；
- 所有取消路径都要验证资源清理；
- 测试默认不得访问云端、读取私有角色或产生费用；
- 真实验收工具放在 `tools/acceptance/`，不得混入普通自动测试；
- 任何公开文档都不能包含真实用户身份、房间号、密钥、token、角色资产或可复用响应 ID；
- 版本状态用“已实现、自动验证、真实验收、已发布”四个层级描述，不能互相替代。

## 16. 常用入口速查

```powershell
# 控制台
.\start_nyx_live.cmd

# 安装后的命令
nyx-live
nyx-live-worker
nyx-memory

# 当前机器回归测试
conda run -n ai_vtuber python -m pytest -q

# 场后 Solo Show 分析
python scripts/analyze_solo_show.py output/logs/stage_events.jsonl

# Git 发布安全检查
python scripts/audit_git_safety.py

# 独立 Motion Deck
python motion_deck/run_studio.py
```

如果文档与代码冲突，以当前代码、测试和真实验收证据为准，并同步修正文档；如果目标文档与发布版本冲突，优先区分“规划目标”和“已发布事实”。
