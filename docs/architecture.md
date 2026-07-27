# Architecture

Nyx Live uses a replaceable-adapter architecture around one streaming
orchestrator. The central rule is that a live reply remains one pass: no second
LLM ranking call, no whole-reply JSON compatibility path, and no delayed
action phase after speech has already been generated.

## Runtime lifecycle

```mermaid
sequenceDiagram
    participant O as Operator console
    participant R as Runtime worker
    participant L as Streaming LLM
    participant T as TTS
    participant V as VTube Studio
    participant M as SQLite memory

    O->>R: start with local-only environment snapshot
    R->>R: validate selected providers and private profile
    R->>L: create stable role-prefix cache
    loop accepted chat messages
        R->>M: load current UID context
        R->>L: stream dynamic turn
        L-->>R: text plus constrained ACT/MOTION markers
        R->>T: stream clean speech segments
        R->>V: dispatch verified local actions
        T-->>V: PCM playback and lipsync envelope
        R->>M: persist raw turn
    end
    O->>R: safe stop
    R->>L: delete live cache
    R->>M: finish session and optionally maintain memory
```

## Component boundaries

| Responsibility | Primary module | Contract |
|---|---|---|
| Live orchestration | `pipeline.py` | Coordinates queues, streaming segments, actions, audio, songs, and memory |
| Process composition | `runtime.py` | Validates providers and assembles concrete adapters |
| Chat input | `chat_input.py` | Produces normalized chat and viewer-entry events |
| LLM | `llm_engine_core.py` | Streams response deltas and manages the explicit cache root |
| TTS | `tts_engine.py`, `tts_factory.py` | Produces files or PCM chunks with segment metadata |
| Semantic actions | `action_registry.py`, `action_markers.py` | Parses a bounded protocol and dispatches only local verified assets |
| VTube Studio | `vts_controller.py` | Hotkeys, parameter curves, expression lifecycle, and lipsync |
| Memory | `memory.py`, `memory_maintenance.py` | UID-scoped persistence, snapshots, evidence validation, and transactions |
| Operator UI | `live_console.py`, `ui/*.qml` | Local configuration, diagnostics, memory editing, and runtime control |
| Local singing | `singing_*.py`, `external_music.py` | Prepared-song playback and offline-only synthesis tools |

The package remains intentionally flat. These modules are cohesive runtime
domains, and introducing nested packages would create import churn without
changing their contracts. Large modules are reduced through factories and
backends where that creates an independently testable boundary.

## Streaming invariant

```mermaid
flowchart TD
    A["LLM delta"] --> B["ActionMarkerParser"]
    B --> C["SpeechSegment"]
    C --> D["TTS chunk queue"]
    C --> E["Action dispatcher"]
    D --> F["Audio player"]
    E --> G["VTS controller"]
    F --> H["PCM-derived mouth envelope"]
    H --> G
```

An action marker belongs to the first audio chunk of the same speech segment.
The marker is removed before synthesis. Invalid, unavailable, unverified, or
profile-incompatible actions fail closed.

## State and trust boundaries

| Public and reproducible | Local and private | Generated and disposable |
|---|---|---|
| Python/QML source | `.env` and API keys | `output/` |
| Synthetic examples | Live2D models and VTS profiles | logs and coverage files |
| Platform filter policy | character prompts and action manifests | caches and temporary WAV files |
| Unit tests | SQLite memory and VTS token | downloaded model weights |

The operator control server binds to `127.0.0.1` on an ephemeral port. The UI
passes an in-memory environment snapshot to the worker. Saved secrets are
masked and blank edits retain the previous value.

## Failure isolation

- Chat filtering happens before cloud calls.
- The live LLM path requires a valid explicit cache root and does not silently
  resend the full character prompt.
- TTS providers are explicit; unknown names raise a configuration error instead
  of falling into a different engine.
- VTS and TTS simulation are real supported branches for public development.
- Optional action assets can fail without stopping chat or speech.
- Memory maintenance writes only after schema, evidence, UID, and confidence
  checks pass inside one transaction.
- A failed song or external music operation restores the normal chat path.

## Extension points

To add a platform, implement `ChatInput` and keep platform filtering in a
non-secret file under `data/platforms/`. To add a TTS backend, implement
`TTSEngine`, add one explicit factory branch and identity, then add factory and
streaming tests. To add an avatar backend, implement `VTSController`; do not put
model-specific hotkeys into generic code.
