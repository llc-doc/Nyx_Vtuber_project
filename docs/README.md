# Documentation

## Start here

- [Project onboarding (Chinese)](project-onboarding.md): project status, runtime flow, module map, development workflow, and handover risks.
- [Architecture](architecture.md): components, lifecycle, trust boundaries, and extension points.
- [Configuration](configuration.md): install profiles, providers, environment variables, and private assets.
- [Operator guide](operator-guide.md): full live-console and production workflow.
- [English overview](README.en.md): concise English project introduction.
- [Nyx 1.0 update goals](nyx-1.0-update-goals.md): product target, architecture, roadmap, costs, and acceptance gates.

## Design

- [Prompt cache and session memory](design/prompt-cache-memory.md)
- [Cache and memory flow](design/cache-memory-flow.md)

## Guides

- [TTS lipsync](guides/lipsync.md)
- [VTube Studio private profile layout](../data/vts_models/README.md)
- [Platform configuration](../data/platforms/README.md)

## Reports

Reports are dated evidence snapshots, not current product documentation:

- [Nyx Live 0.5 status](reports/nyx-live-0.5-status.md)
- [Ark prefix-cache acceptance, 2026-07-25](reports/ark-prefix-cache-acceptance-2026-07-25.md)

## Documentation maintenance

- Run `python tools/render_console_screenshot.py` from the repository root
  whenever `LiveConsole.qml` changes.
- Run the Markdown local-link check described in
  [CONTRIBUTING.md](../CONTRIBUTING.md) before publishing documentation.
