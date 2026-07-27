# 本地点唱私有配置

直播点唱只读取已经准备好的本地音频，不在直播过程中下载、训练、分离或转换歌曲。

复制公开的合成配置：

```powershell
Copy-Item examples/singing/config.example.json data/singing/config.json
New-Item -ItemType Directory -Force data/singing/voices
Copy-Item examples/singing/voice.example.json data/singing/voices/example.json
```

把新配置的 `voice_configs` 改为 `["data/singing/voices/example.json"]`，然后在本机
替换模型、工具和曲库路径。`data/singing/config.json`、
`data/singing/voices/`、歌曲、模型和生成音频均被 Git 忽略。不要把真实声音资产、
歌曲或本机绝对路径提交到公开仓库。

新用户应保持 `.env` 中 `SINGING_ENABLED=0`，直到私有配置和本地曲库验证完成。
