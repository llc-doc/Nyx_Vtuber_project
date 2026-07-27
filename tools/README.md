# Developer tools

`tools/` contains manual engineering and acceptance utilities. These files are
not runtime entry points and never run as part of normal CI.

- `render_console_screenshot.py`: render the current QML console with a
  synthetic profile and no private identifiers.

## `acceptance/`

- `verify_doubao_prefix_cache.py`: paid-provider verification for explicit
  role-prefix cache behavior and token usage.
- `verify_doubao_motion_protocol.py`: paid-provider verification for the
  constrained ACT/MOTION protocol.

Run these only with sanitized profiles and explicit credentials. Normal
regression tests stay under `tests/` and never call cloud services.
