# 独立 Live2D 动作编程插件：Motion Deck 设计方案

> 状态：0.1 可运行实现；核心、Studio、VTS adapter、热键、localhost API 和 Nyx adapter 已编码并通过自动测试。真实双模型、长时间直播和朋友可用性仍需外部验收。
>
> 目标：不依赖摄像头、手机、面捕或专业动捕设备，让主播使用鼠标、键盘或可选手柄实时操纵 Live2D 规范通道，录制、编辑并发布可由全局热键、Stream Deck、AI 或其他直播软件调用的动作资产。

## 1. 产品结论

这项能力不应继续作为 Nyx `ActionTuner` 的一个私有页面，而应成为独立桌面应用和
VTube Studio API 插件。暂用产品名 **Motion Deck**，最终名称发布前再检查冲突。

Motion Deck 同时提供三种身份：

1. **动作录制器**：用鼠标二维控制面板、键盘修饰键或可选手柄进行实时“木偶操纵”；
2. **动作编辑器**：编辑时间轴、关键帧、速度、强度、停顿、表情事件和恢复姿态；
3. **动作播放器**：注册 Windows 全局热键，并通过本机 API 接受 Nyx、Stream Deck
   桥接器或其他直播程序的播放请求。

它不是把真人动作捕捉成数据。它更接近一件实时表演乐器：人直接控制抽象动作通道，
可以分轨录制和反复修整，因此没有动捕设备也能制作有表演意图的动作。

## 2. 为什么必须独立于 Nyx

若把录制器直接做进现有 `action_tuner.py`，会产生四个问题：

- 动作资产依赖 Nyx 的私有模型目录和 Action Registry，朋友难以安装；
- Nyx 运行时和录制器可能同时向 VTS 写相同参数，产生所有权冲突；
- 资产会保存模型参数名，无法跨模型复用；
- 其他机器人、Stream Deck 或真人直播只能复制 Nyx 代码才能调用。

正确边界是：

```mermaid
flowchart LR
    subgraph Inputs["人工编程输入"]
      Mouse["鼠标 XY Pad"]
      Keys["键盘 / 全局热键"]
      Pad["可选手柄 / MIDI"]
    end

    Inputs --> Studio["Motion Deck Studio\n录制、分轨、编辑、验收"]
    Studio --> Asset["可移植 .vtmotion 动作包"]
    Asset --> Engine["Motion Deck Playback Engine\n混合、租约、恢复、限幅"]
    Nyx["Nyx / 其他 AI"] --> LocalAPI["localhost Motion API"]
    StreamDeck["Stream Deck / 直播工具"] --> LocalAPI
    Hotkey["Windows 全局热键"] --> Engine
    LocalAPI --> Engine
    Engine --> Profile["当前模型 Profile"]
    Profile --> VTS["VTube Studio Public API"]
```

Motion Deck 是唯一的实时动作参数写入者。Nyx 不再和它同时创建或注入同名参数，而是向
Motion Deck 请求 `play("curious_tilt", intensity=0.8)`。这能避免 VTS 对同一参数只能由
一个 `set` 模式插件控制的限制。

## 3. 无动捕设备的录制方式

### 3.1 实时木偶控制

默认控制布局：

| 操作 | 默认通道 | 说明 |
|---|---|---|
| 鼠标拖动 XY | `head.yaw` / `head.pitch` | 最常用的转头与俯仰 |
| 鼠标滚轮或侧滑 | `head.roll` | 歪头、回正 |
| 按住 Shift 拖动 | `body.yaw` / `body.pitch` | 身体跟随或反向运动 |
| 按住 Ctrl 拖动 | `gaze.x` / `gaze.y` | 视线先于头部移动 |
| 数字键 / 可配置键 | 语义表情事件 | 微笑、疑惑、害羞等，不保存模型热键名 |
| Space | 标记重音或节拍点 | 方便稍后和台词对齐 |
| F9 / F10 | 开始 / 结束录制 | 可换成用户自己的全局键位 |

输入以 60 Hz 或设备实际刷新率采样，记录单调时钟时间戳和 `[-1, 1]` 规范值。VTS 预览
可以以 30–60 Hz 注入；最终回放帧率和录制采样率分离。

### 3.2 分轨覆录

没有动捕时，要求用户一次同时操纵头、身体、眼神和表情并不现实，因此必须支持覆录：

1. 第一遍只录头部主动作；
2. 循环播放第一遍，第二遍录身体跟随；
3. 第三遍补视线、眨眼或表情事件；
4. 合并预览后微调开始、停顿、重音和恢复姿态。

覆录时未被当前轨道占用的通道保持上一遍数据，不会被写成零。这是无动捕工作流能否真正
好用的关键功能。

### 3.3 Pose-to-Pose 模式

对不擅长实时操纵的用户，再提供姿态编程模式：

- 在模型预览上摆出起始、强调、反应和结束姿态；
- 拖动姿态卡决定时间；
- 选择进入、停留和退出曲线；
- 系统生成初始插值，用户再用鼠标覆录局部细节。

实时录制和姿态编程生成同一种资产，不能维护两套播放器。

## 4. 规范化动作通道

动作包只保存语义通道，不保存 `ParamAngleX`、`AIHeadX` 或某个模型的私有名称。

首版通道：

```text
head.yaw / head.pitch / head.roll
body.yaw / body.pitch / body.roll
gaze.x / gaze.y
eye.left / eye.right / eye.blink
face.smile
breath
stage.position_x / stage.position_y / stage.rotation / stage.scale
```

表情、道具和已经存在的 VTS 热键属于离散事件轨：

```text
expression.activate("curious")
expression.deactivate("curious")
hotkey.trigger("prop.book")
marker("speech_emphasis_1")
```

事件使用语义 ID；每个模型 profile 再把 `curious` 映射到自己的表情文件或现有 VTS
热键。分享动作包时不需要分享朋友的模型文件、表情文件或热键名称。

## 5. 模型映射与初次安装

Motion Deck 提供两种模式。

### 5.1 快速兼容模式

对采用标准 VTS 输入映射的模型，直接使用 `FaceAngleX/Y/Z`、身体、眼睛等标准输入。
优点是连接后就能试；缺点是可能与面捕输入竞争，因此只适合制作和快速预览。

### 5.2 Nyx 共享输入模式

插件复用 Nyx 已经建立的稳定 VTS 输入契约：

```text
AIHeadX, AIHeadY, AIHeadZ
AIBodyX, AIBodyY, AIBodyZ, AIBreath
EyeRightX, EyeRightY, EyeOpenLeft, EyeOpenRight, MouthSmile
```

Nyx 与 Motion Deck 不再分别维护两套模型输入，因此已配置 Nyx 的模型无需在 VTS 来回
切换或再次映射。其他虚拟主播仍可使用这套公开输入契约，并为自己的模型初次映射一次。
VTS Public API 可以创建和持续注入 custom parameters，但不能替用户修改完整的模型输入
输出映射；向导仍通过正负测试脉冲验证方向、幅度和回中，而不是猜参数名。旧版 `MD*`
profile 会保留备份，并在本地迁移输入名，不改动用户已经校准的缩放、反向、限幅和事件。

每个模型 profile 只保存：

```json
{
  "schema": "motiondeck-profile-v1",
  "model_id": "VTS returned model ID",
  "channels": {
    "head.yaw": {
      "input": "AIHeadX",
      "scale": 0.85,
      "invert": false,
      "offset": 0.0,
      "clamp": [-1.0, 1.0],
      "fade_in_ms": 120,
      "fade_out_ms": 180
    }
  },
  "events": {
    "curious": {"kind": "vts_hotkey", "target": "model-local hotkey ID"}
  }
}
```

profile 与动作包分离。动作包可公开分享，profile 通常由模型所有者本地保存；只有模型作者
明确允许时才共享具体映射。

共享输入不等于允许两个插件同时写入。Nyx 与 Motion Deck 握手成功后，Nyx 必须释放
`AIHead*`、`AIBody*`、`AIBreath` 及双方共享的眼睛/微笑输入权重，由 Motion Deck 成为
唯一动作写入者；`AIMouthOpen` 嘴型和 Nyx 表情系统不交接。Motion Deck 未在线时，Nyx
继续使用内置动作执行器。

## 6. `.vtmotion` 可移植动作包

`.vtmotion` 是 ZIP 容器，但首版也允许直接读取同结构文件夹，便于 Git 审查。

```text
curious-tilt.vtmotion
├── manifest.json
├── motion.json
├── thumbnail.png          可选
├── preview.webm           可选；不得包含私有 OBS 画面
└── LICENSE.txt
```

`manifest.json` 包含：

- 稳定 asset ID、名称、作者、版本、许可证；
- 语义意图、情绪、适用场景和不适用场景；
- 时长、所需规范通道、是否可循环；
- 打断策略、冷却、默认强度、回中要求；
- 编辑器版本、schema 版本和内容哈希。

`motion.json` 同时保留：

- 原始 take 的时间戳采样，便于以后重新处理；
- 当前发布版关键帧；
- 每通道插值、平滑、时间缩放和振幅；
- 表情/热键/语音节拍事件轨；
- 中性起点和结束恢复策略。

公开包禁止脚本、可执行文件、绝对路径、网络请求和任意 shell 命令。导入时验证 schema、
文件数量、解压大小、动作时长、通道白名单、数值范围和事件类型，避免动作分享变成插件
执行入口。

## 7. 录制后处理

默认处理链路：

```text
raw samples
  → 丢失帧补齐
  → 可调低通 / One Euro 平滑
  → 保留极值和节拍标记的关键帧简化
  → 中性起点/终点检查
  → 速度、加速度和 jerk 限制
  → 人工时间轴复核
  → 发布 take
```

不能只用均匀抽帧，否则点头峰值、突然回看和停顿都会被磨平。简化算法必须锁定人工节拍点、
局部极值和表情事件附近的帧。

编辑器至少需要：多通道曲线、范围缩放、反转、时间拉伸、循环区间、复制/镜像、撤销重做、
A/B take 对比和原始 take 恢复。自动“自然化”只能生成候选版本，不能覆盖原始录制。

## 8. 回放混合与人工接管

播放器使用通道所有权租约，而不是简单把所有曲线相加：

| 层 | 典型来源 | 优先级 |
|---|---|---:|
| emergency | 清空、回中、断开 | 100 |
| manual_live | 用户正在拖动控制器 | 90 |
| authored_motion | 热键或 AI 触发的动作包 | 60 |
| tracking | 面捕或其他跟踪输入 | 30–50 |
| idle | 呼吸、微摆、眨眼 | 10 |

租约包含通道、优先级、最长占用时间、淡入淡出、是否允许叠加和取消令牌。释放时先降低注入
权重，再交还面捕或待机层，不能瞬间写零造成姿态跳变。

播放器需要支持：

- `replace`：新动作抢占同通道旧动作；
- `queue`：等待旧动作结束；
- `blend_add`：仅供摇晃、受击等明确可叠加效果；
- `ignore_if_busy`：直播中宁可不播也不破坏当前表演；
- `hold_to_play`：按住键播放，松开平滑恢复；
- `toggle_loop`：适合持续姿态或舞蹈循环。

## 9. 键位和外部调用

### 9.1 全局键位

Motion Deck 自己使用 Windows `RegisterHotKey` 注册全局键位并保存：

```text
Ctrl+Alt+1 → curious_tilt
Ctrl+Alt+2 → emphatic_nod
Ctrl+Alt+3 → look_away_shy
```

冲突、重复和系统保留组合必须在保存时报告。应用不应使用低层键盘记录器，也不记录用户
输入内容。

VTS API 能列出和触发现有 VTS hotkey，但出于安全原因不会向插件返回实际键盘组合，API
也没有通用的“创建并绑定键盘热键”接口。因此首版不能宣称自动把动作写入 VTS 的 Hotkey
设置。若用户一定要使用 VTS 原生热键，可额外导出 `.motion3.json`，再由用户在 VTS 中
手动创建 `TriggerAnimation` 热键；这是一条兼容导出路线，不是主要运行方式。

### 9.2 本机 Motion API

仅绑定 `127.0.0.1`，使用每次启动生成的会话 token：

```text
GET  /v1/capabilities
GET  /v1/assets
POST /v1/play    {asset_id, intensity, speed, request_id, interrupt_policy}
POST /v1/stop    {request_id | channel | all}
GET  /v1/state
WS   /v1/events  started / completed / cancelled / rejected
```

API 返回实际接受、拒绝和完成事件，调用方不能因为 HTTP 请求成功就假定动作已经播出。
首版不监听局域网，不提供任意插件脚本系统。

## 10. 与 Nyx 的集成

Nyx 只新增一个 `MotionDeckClient` 适配器：

```text
LLM 选择 MOTION:tilt_left.medium
  → ActionRegistry 解析为 semantic motion ID
  → 当前模型验收表确认允许
  → MotionDeckClient.play(asset_id, intensity, request_id)
  → Motion Deck 执行租约、profile 映射和 VTS 注入
  → started/completed/rejected 写入 Nyx EventLog
```

现有 `curves.json` 可提供一次性导入器；Motion Deck 资产也可以下转换为当前简单曲线格式。
长期应让 Motion Deck 成为真人热键和 AI 动作的共同执行层，避免维护两套混合器。

AI 仍然只能调用本地已安装、通过模型验收的语义 asset ID，不能提交任意关键帧、VTS 参数、
文件路径或全局键位。

## 11. 发行与分享

建议从第一天作为独立包开发：

```text
motion-deck/
├── motiondeck_core/       资产、曲线、混合、租约；无 Qt、无 Nyx
├── motiondeck_vts/        VTS API adapter
├── motiondeck_studio/     PySide6 / QML 编辑器
├── motiondeck_server/     localhost API
├── motiondeck_sdk/        Python client 与协议 schema
├── examples/              合成模型 profile 和 CC0 动作包
└── tests/
```

便携构建暂缓。当前只维护从终端启动的 Python 开发版；实时操纵手感、自动回中、断线恢复
以及真实模型连续测试通过后，才重新选择 PyInstaller 或 Nuitka。代码许可证与动作包许可证
分开；动作作者可以选择 CC0、CC BY 或保留权利。默认诊断包不得包含模型文件、VTS token、
用户名、热键、私有参数映射和录屏。

发布给朋友时的最短流程应是：

1. 下载并运行 Motion Deck；
2. 在 VTS 弹窗中授权插件；
3. 选择快速模式或跟随向导完成隔离参数映射；
4. 导入动作包，按“测试正负方向”；
5. 绑定全局键位并进入直播。

如果这五步不能在十分钟内完成，说明产品仍然是开发工具而不是主播插件。

## 12. 实施顺序与通过门

### Spike：证明 API 和手感（2–4 天）

- 独立插件身份连接 VTS、列出当前模型与参数；
- 鼠标 XY 控制 head yaw/pitch，稳定注入 30–60 Hz；
- 录制原始 take、回放、停止并平滑交还；
- 一个 Windows 全局热键触发回放；
- 验证与正在运行的面捕输入如何冲突和淡出。

**通过门：** 真实模型连续录制/回放 30 次，无残留参数所有权、明显跳回或未释放热键。

### MVP：朋友可以独立使用（2–4 周）

- 多通道、分轨覆录、Pose-to-Pose、时间轴编辑和撤销；
- `.vtmotion` 导入导出和 schema 校验；
- 模型 profile 向导、正负脉冲测试、全局热键管理；
- 本机 Motion API、便携 Windows 构建、合成公开 fixture；
- 崩溃恢复、自动回中、诊断导出和用户文档。

**通过门：** 两位非开发者、两个参数命名不同的模型，在不修改源码的情况下完成安装、
映射、录制、键位触发和动作包交换。

### Nyx 集成（1–2 周）

- `MotionDeckClient` 和能力握手；
- Action Registry 映射和视觉验收迁移；
- 动作 started/completed/rejected 进入 Nyx EventLog；
- TTS 分段首帧同步、打断、紧急停止和降级测试。

**通过门：** Motion Deck 不运行时 Nyx 安全降级；运行时真人热键和 AI 动作由同一租约系统
仲裁，AI 无法调用未安装或未验收资产。

### 后续而非 MVP 阻塞项

- MIDI、手柄高级映射和 Stream Deck 原生插件；
- `.motion3.json` 导入导出；
- 动作市场、签名包和在线更新；
- 音频节拍自动标记、动作风格迁移和 AI 辅助清理；
- Warudo、Inochi2D 或其他输出 adapter。

## 13. 当前项目可直接复用与必须重做的部分

可复用：

- `vts_controller.py` 的认证、custom parameter 创建和参数注入经验；
- `ActionRegistry` 的语义动作白名单、冷却和模型验收思想；
- `ActionTunerWindow.qml` 的曲线编辑交互；
- 当前 `curves.json` 关键帧与动作预览样本。

必须独立重做：

- 不引用 Nyx profile、记忆、LLM、TTS 或 `pipeline.py` 的核心包；
- 通用资产 schema、profile schema、租约式混合器和 crash-safe 回中；
- 原始 take、分轨覆录、全局热键与 localhost SDK；
- 面向非开发者的安装向导和隐私安全边界。

直接复制当前 `PyVTSController` 并公开并不合适：它同时承担 Nyx 嘴型、自然待机、表情、
角色私有热键和动作曲线，不能作为通用插件 API。

## 14. 已确认的 VTS API 现实边界

- VTS 插件是外部程序，通过 Public API 连接；用户需要在 VTS 内开启 API 并首次授权；
- API 可以列出 Live2D 参数、创建 custom input parameters、持续注入默认或自定义输入；
- 被控制参数至少每秒需要重新发送一次，否则所有权会释放；
- `set` 模式通常只允许一个插件控制同一参数，`add` 可用于少数明确叠加效果；
- API 可以列出和触发现有 VTS hotkey，但不会返回其实际键盘组合；
- 模型自身的输入到 Live2D 输出映射仍需要用户在 VTS 中配置和验收。

实现前应再次核对官方开发页，因为 API、安全限制和 VTS 行为可能随版本变化：

- <https://github.com/DenchiSoft/VTubeStudio>
- <https://github.com/DenchiSoft/VTubeStudio/wiki/Plugins>
- <https://github.com/DenchiSoft/VTubeStudio/wiki/VTS-Model-Settings>

## 15. 0.1 实现清单与真实验收边界

当前实现位于仓库独立子项目 `motion_deck/`，并且没有导入 Nyx 的角色、LLM、TTS、记忆或
私有模型模块：

- `models.py` / `assets.py`：严格 schema、安全 ZIP、哈希和规范通道；
- `recorder.py` / `sampling.py` / `processing.py`：单调时钟录制、插值、分轨覆录、平滑、
  极值/节拍保留、起止回中；
- `mixer.py`：通道占用、优先级、六种打断策略、冷却与事实生命周期事件；
- `vts.py` / `profile.py`：独立授权、当前模型校验、标准/隔离输入、测试脉冲与渐降释放；
- `hotkeys.py` / `server.py`：Windows 系统热键、仅回环 API、随机令牌与 WebSocket 事件；
- `studio.py` / `ui/MotionDeck.qml`：XY 操纵、60 Hz 录制、轨迹预览、覆录、候选处理、动作库、
  profile 模式、测试和热键绑定；
- `src/ai_vtuber/motion_deck_client.py`：Nyx 的可选发现、已安装资产白名单、事件审计和断开降级；
- 当前不保留 EXE、ZIP、PyInstaller venv 或便携构建脚本；先以 Python 开发态完成真实模型
  手感和稳定性验收，再恢复发布工程。

自动测试覆盖 schema、恶意/篡改包、覆录、处理、profile、热键解析、租约/打断、API 鉴权、
WebSocket 生命周期、VTS 请求和 Nyx 运行时发现。既往便携构建结果不再视为当前发布物，
相关产物已清理。

这些结果仍不等于真人直播验收。下列通过门只能由用户在 VTS 和真实模型上完成，不能由
离线测试冒充：第一模型连续录制/回放 30 次；第二个参数命名不同模型的 profile 迁移；
与面捕/待机/嘴型同时运行时的视觉冲突；朋友在不改源码情况下十分钟内完成安装、映射、录制、
交换动作包和绑定热键；长时间直播中的 CPU、丢帧、断线重连和动作主观自然度。
