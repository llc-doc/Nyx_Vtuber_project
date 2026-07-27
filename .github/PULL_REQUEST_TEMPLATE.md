## What changed

<!-- Summarize the behavior and files changed. -->

## Why

<!-- Explain the user/developer impact and root cause when applicable. -->

## Validation

- [ ] `python -m ruff check src scripts tools tests`
- [ ] `python -m pytest -q`
- [ ] `python -m build`
- [ ] `python scripts/audit_git_safety.py`

## Safety

- [ ] No credentials, cookies, viewer data, local paths, databases, character
      prompts, Live2D assets, voice models, songs, or generated output included.
- [ ] Examples and tests use synthetic fixtures.
- [ ] Streaming and fail-closed provider/action behavior remains intact.
