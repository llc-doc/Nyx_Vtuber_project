# Contributing

Thank you for improving Nyx Live. Keep changes small enough to verify and
preserve the streaming, privacy, and model-isolation invariants.

## Development setup

```powershell
py -3.10 -m venv .venv
.\.venv\Scripts\python -m pip install --upgrade pip
.\.venv\Scripts\python -m pip install -e ".[dev]"
Copy-Item .env.example .env
```

Run the local quality gates:

```powershell
python -m ruff check src scripts tools tests
python -m pytest -q
python -m build
python scripts/audit_git_safety.py
```

When the operator console changes visually, regenerate the public screenshot
from the current QML and synthetic fixture:

```powershell
python tools/render_console_screenshot.py
```

## Design rules

- Preserve one-pass streaming. Do not add a non-streaming whole-reply JSON path,
  a second LLM ranking call, or action triggering after the full reply.
- Keep semantic action selection in the LLM and physical asset resolution
  local, bounded, model-scoped, and fail-closed.
- Put provider selection in explicit factories. Unknown provider names must
  raise a clear configuration error.
- Keep the operator control server on loopback.
- Use synthetic identities, model profiles, hotkeys, songs, and paths in tests
  and examples.
- Do not weaken the safety audit to make a private asset pass.

## Pull requests

Explain what changed, why it changed, user impact, and validation. Add tests for
behavioral changes. Update the README or relevant design document when a
provider, configuration key, entry point, or feature boundary changes.

Never include `.env`, cookies, API keys, local databases, logs, character
prompts, Live2D assets, voice models, songs, or absolute user paths.
