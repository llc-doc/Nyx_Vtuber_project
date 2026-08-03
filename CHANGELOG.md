# Changelog

This project follows semantic versioning for public runtime and configuration
contracts.

## [Unreleased]

- Added a hybrid audience fast lane: viewer messages can enter the existing
  one-pass Actor stream immediately while Nyx Executive retains ownership of
  the following topic direction.
- Added sentence-boundary audience preemption, bounded complete-sentence speech,
  provider finish-reason auditing, and fail-closed reserved-marker filtering.
- Added recoverable Executive contract normalization, completed-topic cooldown,
  distinct phase gates, and live-show latency/safety/repetition metrics.
- Standardized public repository metadata, documentation, CI, templates, and
  secret-safe examples.
- Moved live worker composition into the installable package while retaining
  the legacy script command.
- Made simulated TTS and VTS explicit supported providers.
- Rejected unknown providers instead of silently selecting another backend.
- Connected the existing ElevenLabs adapter through the explicit TTS factory
  and provider selector instead of leaving it unreachable.

## [0.5.0] - 2026-07-27

- Added the Qt Quick operator console, explicit role-prefix caching, UID-scoped
  memory maintenance, semantic ACT/MOTION actions, expression tuning, local
  idle performance, welcome batching and caching, director controls, and local
  prepared-song playback.
