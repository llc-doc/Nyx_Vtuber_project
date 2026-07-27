# Script catalog

Production logic belongs in `src/ai_vtuber`. Scripts are thin compatibility
entry points or explicit operator tools.

## Runtime compatibility

- `../start_nyx_live.cmd`: Windows one-click console launcher with environment
  discovery.
- `run_live_console.py`: source-checkout wrapper for `nyx-live`.
- `run_interactive_live.py`: source-checkout wrapper for `nyx-live-worker`.
- `run_tts_service.py`: local CosyVoice service.

## Maintenance and setup

- `run_memory_maintenance.py`: retry post-session memory maintenance.
- `download_cosyvoice_models.py`: download the public CosyVoice model.
- `enroll_aliyun_voice.py`: create an Aliyun custom voice.
- `list_audio_devices.py`: list local output devices.
- `batch_synthesize_songs.py`: offline-only local song preparation.

## Release checks

- `audit_git_safety.py`: mandatory pre-push scan of Git-selected files.

Paid-provider diagnostics live under [`tools/acceptance/`](../tools/acceptance/)
and never run as application entry points. Automated regression tests live
only under `tests/` and use synthetic fixtures.
