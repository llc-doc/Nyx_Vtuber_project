# Nyx Live

> Streaming-first AI VTuber runtime for Bilibili, LLM, TTS, VTube Studio, memory, and local performance.

[![CI](https://github.com/llc-doc/Nyx_Vtuber_project/actions/workflows/ci.yml/badge.svg)](https://github.com/llc-doc/Nyx_Vtuber_project/actions/workflows/ci.yml)
[![Python 3.10–3.12](https://img.shields.io/badge/python-3.10%E2%80%933.12-3776AB.svg)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
[![VTube Studio](https://img.shields.io/badge/VTube%20Studio-pyvts-8B5CF6.svg)](https://denchisoft.com/)

[English overview](docs/README.en.md) · [操作手册](docs/operator-guide.md) · [架构](docs/architecture.md) · [配置参考](docs/configuration.md) · [参与贡献](CONTRIBUTING.md)

Nyx Live 不是把聊天、语音和 Live2D 简单串联的演示脚本。它把直播需要的低延迟、
可中断、可观测和私有资产隔离作为第一等约束：回复只走一次流式 LLM，动作标记在文本
流中实时解析，TTS 音频块、表情和身体运动绑定到同一句话；角色资产、密钥、记忆库和
音色不进入公开仓库。

![Nyx Live Qt Quick 直播控制台](docs/live_console_preview.png)

## 为什么它不同

- **一次流式链路**：LLM 输出、语义动作解析、TTS 分段和播放并行推进，不增加第二次
  排序模型调用，也不等待整段回复结束后再触发动作。
- **受限语义动作协议**：模型只选择
  `<ACT:emotion.intent.intensity[.style]>` 与 `<MOTION:motion.intensity>`；
  本地注册表再把语义编译成当前 Live2D 模型已验收的表情、热键和参数曲线。
- **动作与台词同时间轴**：标记从语音文本中移除，并绑定到对应语音块；未映射或未验收
  的动作直接忽略，不会随机替换。
- **显式角色前缀缓存**：开播创建稳定的角色缓存根，每条弹幕只发送当前 UID 的动态尾部；
  缓存失败时拒绝退回到重复发送完整人设的高成本路径。
- **UID 隔离记忆**：SQLite 保存原始场次，主模型只读取当前角色与当前观众的短期上下文
  和已确认长期记忆；场次后维护采用证据校验和事务提交。
- **原生运营控制台**：PySide6 + Qt Quick/QML 提供密钥遮罩、模型切换、实时诊断、
  记忆管理、导演指令、欢迎语和动作调节，不要求主播手改运行中的配置文件。
- **本地演出优先**：无弹幕表演、嘴型、VTS 参数曲线、欢迎语缓存和本地点唱不消耗主 LLM。

## 能力边界

| 模块 | 开箱安全模式 | 可选真实接入 | 设计边界 |
|---|---|---|---|
| 弹幕 | 终端输入 | Bilibili `blivedm` | 过滤、去重、限流发生在 LLM 前 |
| LLM | 本地模拟回复 | Volcengine Ark / Doubao | 单次流式回复；固定角色缓存根 |
| TTS | 依赖零的模拟音频 | Aliyun CosyVoice、Kokoro、Local CosyVoice、ElevenLabs | 音频块携带动作元数据 |
| Live2D | 模拟控制器 | VTube Studio / `pyvts` | 私有模型配置和动作资产不公开 |
| 记忆 | 本地 SQLite | Doubao 独立维护模型 | 按角色、UID、场次隔离 |
| 点唱 | 默认关闭 | 本地成品曲库 + 可选离线 MSST/DDSP | 直播时不下载、不训练、不现场分离 |

公开仓库不包含 Live2D 模型、人设正文、VTS token、API Key、Bilibili Cookie、SQLite
记忆、歌曲、音色模型或下载的大模型权重。仓库提供代码、合成示例配置和验证方式。

## 数据流

```mermaid
flowchart LR
    A["Terminal / Bilibili"] --> B["Filter, deduplicate, queue"]
    B --> C["UID-scoped context"]
    C --> D["Streaming LLM"]
    D --> E["ACT / MOTION parser"]
    E --> F["Streaming TTS"]
    E --> G["Verified local action registry"]
    F --> H["Audio playback + lipsync"]
    G --> I["VTube Studio"]
    H --> I
    C --> J[("SQLite sessions")]
    J --> K["Post-session memory maintenance"]
```

完整生命周期、失败隔离和扩展点见 [架构说明](docs/architecture.md)。

## 五分钟开始

推荐 Windows 10/11 与 Python 3.10。以下安全演示不需要 API Key、Live2D 模型或云服务：

```powershell
git clone https://github.com/llc-doc/Nyx_Vtuber_project.git
Set-Location Nyx_Vtuber_project

py -3.10 -m venv .venv
.\.venv\Scripts\python -m pip install --upgrade pip
.\.venv\Scripts\python -m pip install -e ".[ui]"
Copy-Item .env.example .env
```

打开运营控制台：

```powershell
.\.venv\Scripts\nyx-live
```

运行终端端到端安全演示：

```powershell
.\.venv\Scripts\nyx-live-worker
```

输入任意文本，输入 `/quit` 退出。`.env.example` 是可提交的字段模板；`.env` 是本机运行
配置和密钥容器，两者职责不同，并非重复文件。Git 会忽略 `.env`。

接入真实链路时按需安装：

```powershell
# Qt 控制台、VTube Studio、Bilibili、Aliyun 和基础音频
.\.venv\Scripts\python -m pip install -e ".[ui,vts,bilibili,aliyun,audio]"
```

然后从控制台的“API 设置”填写密钥，并按
[配置参考](docs/configuration.md) 和 [操作手册](docs/operator-guide.md) 准备私有模型配置。

## 仓库结构

```text
.
├── .github/                 CI、依赖更新、Issue 与 PR 模板
├── data/                    可公开的平台策略和私有资产目录说明
├── docs/
│   ├── design/              当前设计与数据流
│   ├── guides/              专题操作指南
│   ├── reports/             可复验的历史验收记录
│   └── architecture.md      组件边界和扩展点
├── examples/                不含真实身份与资产的合成配置
├── scripts/                 兼容入口、维护工具和显式诊断工具
├── src/ai_vtuber/           可安装的运行包
└── tests/                   无云凭据、无私有资产的回归测试
```

核心运行装配位于 `src/ai_vtuber/runtime.py`，`scripts/run_interactive_live.py` 仅是旧命令的
兼容包装。脚本用途分类见 [scripts/README.md](scripts/README.md)。

## 开发与验证

```powershell
python -m pip install -e ".[dev]"
python -m ruff check src scripts tools tests
python -m pytest -q
python -m build
python scripts/audit_git_safety.py
```

测试默认使用合成身份、临时目录、模拟模型和模拟控制器；不会请求真实云服务或读取私有
角色资产。贡献前请阅读 [CONTRIBUTING.md](CONTRIBUTING.md) 和
[SECURITY.md](SECURITY.md)。

## 当前限制

- 完整直播链路以 Windows、VTube Studio 和本机音频设备为主要目标。
- Bilibili 进房事件受平台推送、合并和限流影响，不能保证识别所有静默观众。
- VTube Studio 公共 API 没有任意表情权重和自定义表情缓动；调节器只暴露真实可生效能力。
- 角色人设、模型和动作验收清单属于创作者资产，需要使用者自行制作。
- 游戏模块尚未纳入 0.5 版本。

## License

代码以 [MIT License](LICENSE) 发布。第三方模型、声音、歌曲、Live2D 资产和平台内容仍受
各自许可证、授权和平台规则约束。
