# TTS 嘴型同步

当前播放器默认使用 Windows 默认输出设备。要让 VTube Studio 的 Advanced Lipsync 分析本地 TTS，需要把同一份音频路由到虚拟音频输入。

## 配置

1. 安装 [VB-CABLE](https://vb-audio.com/Cable/)，按安装程序提示完成后重启 Windows。
2. VTube Studio：Settings → General → Voice-based Lipsync → Advanced Lipsync，启用 `Use microphone`，选择虚拟线的输入端，通常类似 `CABLE Output (VB-Audio Virtual Cable)`。
3. 列出本机播放设备：

```powershell
python scripts/list_audio_devices.py
```

4. 把对应的播放端 Index 或完整 Name 写入 `.env`。Python 播放端通常类似 `CABLE Input (VB-Audio Virtual Cable)`，以脚本实际显示为准：

```dotenv
AUDIO_OUTPUT_DEVICE=设备Index或完整设备名称
```

5. 在 VTube Studio Lipsync 设置中执行自动嘴型设置或校准，并确认 `VoiceVolumePlusMouthOpen` 映射到嘴巴张合参数。

## 运行

```powershell
python scripts/run_interactive_live.py
```

链路为：终端弹幕 → LLM → Kokoro TTS → 虚拟音频线 → VTube Studio Advanced Lipsync → Live2D 嘴型。

如果 `AUDIO_OUTPUT_DEVICE` 留空，程序会恢复使用普通 Windows 默认扬声器。
