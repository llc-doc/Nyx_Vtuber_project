# Security and private assets

This repository intentionally excludes local credentials and creator-owned
VTuber assets.

Never commit:

- `.env`, API keys, cookies, Bilibili `SESSDATA`, room/user identifiers;
- `data/*.sqlite3`, `data/vts_token.txt`, logs, or generated output;
- Live2D models, character prompts, VTS hotkeys, expressions, action registries;
- voice-conversion checkpoints, voice profiles, songs, or generated audio;
- downloaded LLM/TTS weights and bundled third-party runtime environments;
- absolute local paths containing a Windows user name.

Before every push, run:

```powershell
python scripts/audit_git_safety.py
```

The audit checks files selected by Git, not merely files present in the working
directory. A clean result does not replace secret rotation: if a credential was
ever committed, revoke it immediately and remove it from Git history.
