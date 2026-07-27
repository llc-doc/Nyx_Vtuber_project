# Nyx Live

Nyx Live is a streaming-first AI VTuber runtime for live chat, LLM responses,
speech synthesis, VTube Studio, viewer memory, and local performance.

Its main design choices are:

- one-pass streaming from the LLM into sentence-level TTS and avatar actions;
- a constrained semantic ACT/MOTION protocol compiled into model-local,
  operator-verified actions;
- explicit role-prefix caching with a fail-closed live request path;
- profile- and viewer-scoped SQLite memory with post-session maintenance;
- a native PySide6 and Qt Quick operator console;
- strict separation between public code and private credentials, character
  prompts, Live2D models, voice assets, songs, and runtime databases.

The public defaults use terminal input and simulated LLM, TTS, and VTS
providers, so contributors can run tests without cloud credentials or creator
assets.

```powershell
py -3.10 -m venv .venv
.\.venv\Scripts\python -m pip install -e ".[ui,dev]"
Copy-Item .env.example .env
.\start_nyx_live.cmd
```

The launcher opens the operator console; it does not contact live services.
Review the selected profile and providers, then click **一键开播** to start
the worker. The console screenshot in the main README is rendered from the
current QML with a synthetic public profile.

See the [main README](../README.md), [architecture](architecture.md),
[configuration reference](configuration.md), and
[contribution guide](../CONTRIBUTING.md).
