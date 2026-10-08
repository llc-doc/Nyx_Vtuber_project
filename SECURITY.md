# Security policy

## Supported versions

| Version | Security updates |
|---|---|
| 0.6.0 prereleases | Supported |
| 0.5.x | Supported |
| Earlier prototypes | Not supported |

## Reporting a vulnerability

Do not open a public issue containing a vulnerability, credential, cookie,
viewer identity, private prompt, model name, or local path.

Use the repository Security tab and private vulnerability reporting when it is
available. Otherwise contact the repository owner privately through the GitHub
profile and include only the minimum sanitized reproduction. You should receive
an acknowledgement within seven days.

## Local trust boundary

Nyx Live handles creator-owned assets and credentials on the operator machine.
The public repository intentionally excludes:

- `.env`, API keys, Bilibili cookies, room/user identifiers, and VTS tokens;
- SQLite memory databases, logs, generated replies, and audio caches;
- Live2D models, character prompts, VTS hotkeys, expressions, and action assets;
- voice-conversion checkpoints, voice profiles, songs, and generated audio;
- downloaded LLM/TTS weights and bundled third-party runtime environments;
- absolute paths containing a local Windows user name.

The runtime control server must stay bound to `127.0.0.1`. Do not expose it to a
LAN or the public internet.

## Before every push

```powershell
python scripts/audit_git_safety.py
```

The audit checks files selected by Git, including untracked non-ignored files,
for forbidden paths, oversized data, secret patterns, and private local paths.
It is a release gate, not secret rotation. If a credential was ever committed,
revoke it immediately and remove it from Git history.
