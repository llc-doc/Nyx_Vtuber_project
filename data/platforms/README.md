# 平台接入配置

每个平台使用独立的配置文件，便于将来增加 Twitch、抖音或其他弹幕来源。

当前配置：

- `bilibili.json`：B 站非敏感过滤和队列策略

房间号和 `SESSDATA` 仍放在项目根目录 `.env`：

```dotenv
CHAT_INPUT_PROVIDER=bilibili
BILIBILI_ROOM_ID=0
BILIBILI_SESSDATA=
BILIBILI_CONFIG_PATH=data/platforms/bilibili.json
```

`ignored_users`、`ignored_text_patterns`、重复消息时间和队列大小均可在平台 JSON 中调整。
`SESSDATA` 不要写入 JSON，也不要提交到 Git。
