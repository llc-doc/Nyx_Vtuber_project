# Motion Deck

Motion Deck 是一个独立的 VTube Studio 桌面插件：不用摄像头、手机或动捕设备，主播只用鼠标就能操纵 Live2D 的头部、身体和视线，分轨录制后保存为可分享的 `.vtmotion` 动作包，并映射到 Windows 全局热键。Nyx、Stream Deck 桥接器或其他 AI 可以通过带会话令牌的 localhost API 调用已经安装的动作，但不能提交任意 VTS 参数。

## 已实现

- 鼠标 XY + Roll 实时控制，60 Hz 单调时钟录制，30 Hz VTS 回放；
- 头部、身体、视线分轨覆录，未覆录通道原样保留；
- 原始 take 永久保留，平滑、关键帧精简、起止回中和撤销均生成候选版本；
- 规范通道、逐模型 profile、标准输入快速模式和 Nyx 共享输入模式；
- 安全 `.vtmotion` ZIP 校验、内容哈希、导入/导出和 CC0 合成示例；
- `replace`、`queue`、`blend_add`、`ignore_if_busy`、`hold_to_play`、`toggle_loop`；
- Windows `RegisterHotKey` 全局热键，不安装低层键盘钩子、不记录键盘内容；
- 仅监听 `127.0.0.1`、每次启动随机令牌的 HTTP/WebSocket API；
- Nyx 的可选 `MotionDeckClient`、已安装资产白名单、生命周期事件和断开降级。

## 开发运行

需要 Windows、Python 3.10+ 和已开启 Public API 的 VTube Studio。

```powershell
cd motion_deck
python -m pip install -e ".[ui]"
python -m motiondeck studio
```

首次点击“连接 VTube Studio”后，在 VTS 弹窗中允许 Motion Deck。建议直播使用“Nyx 兼容模式”：头部和身体直接复用 `AIHeadX/Y/Z`、`AIBodyX/Y/Z`、`AIBreath`，眼睛与微笑复用 VTS 标准输入。已经为 Nyx 配置过的模型不需要重新映射；其他主播的模型仍只需初次映射一次。旧版 `MD*` profile 会自动备份并迁移，同时保留缩放、反向、限幅与事件设置。点击“测试正向脉冲并释放”检查方向和幅度。

录制流程：

1. 选择“头部”，开始录制并拖动 XY 面板；
2. 结束后选择“身体”或“视线”，再次录制即会覆录该轨；
3. 使用“平滑 + 精简”和“起止回中”生成发布候选，必要时撤销；
4. 保存 `.vtmotion`，在左侧动作库双击预览，再绑定例如 `Ctrl+Alt+1`。

## 本地 API

运行时握手写在当前用户的 `%LOCALAPPDATA%\MotionDeck\runtime.json`，退出时删除。该文件包含本次启动的 URL 与随机令牌，不能上传或写入日志。请求也可使用 `X-MotionDeck-Token` 或 `Authorization: Bearer ...`。

```text
GET  /v1/capabilities
GET  /v1/assets
POST /v1/play   {"asset_id":"example.curious-tilt","intensity":0.8,"request_id":"demo-1"}
POST /v1/stop   {"request_id":"demo-1"} 或 {"all":true}
GET  /v1/state
WS   /v1/events
```

成功接收 HTTP 请求不等于动作已经完成。调用方应读取 `started / completed / cancelled / rejected` 事件。

Nyx 集成默认关闭。安装 `aiohttp` 后，在 Nyx `.env` 设置 `MOTION_DECK_ENABLED=1`；先启动 Motion Deck，再启动 Nyx，即可自动发现本次令牌。握手成功后 Nyx 会暂停自身的待机动作与动作曲线写入，将共享动作输入交给 Motion Deck，但嘴型 `AIMouthOpen` 与表情系统保持工作；Motion Deck 未启动时，Nyx 继续使用内置动作。Nyx 只会调用 Motion Deck 返回的已安装 asset ID。

## 当前开发方式

```powershell
Set-Location .\motion_deck
python -m pip install -e ".[ui,dev]"
python run_studio.py
```

也可以在完成一次安装后双击 `start_motion_deck.cmd`。当前阶段只维护 Python 开发版；便携
EXE、ZIP 和 PyInstaller 构建入口已移除，等实时手感、回中、断线恢复及真实模型连续测试
通过后再恢复发布流程。运行测试使用：

```powershell
python -m pytest -q tests
```

完整协议与尚需真人验收的项目见[设计方案](../docs/design/standalone-motion-authoring-plugin.md)。代码采用 MIT；动作包拥有独立许可证字段。
