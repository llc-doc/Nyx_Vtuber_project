# Changelog

This project follows semantic versioning for public runtime and configuration
contracts.

## [Unreleased]

## [0.6.0-alpha.1] - 2026-10-09

- Replaced the verbose Executive proposal with a compact v3 contract, removed
  duplicated autonomous transcript events from planner context, and reduced a
  real-session context snapshot from 9,603 to 5,181 characters.
- Unified autonomous sentence/character limits with the model stage contract;
  invalid or sentence-less provider output now fails silently instead of
  speaking a scripted format apology, while actual speech becomes the public
  entry summary and closing payoff.
- Raised the segment hard stop from four to six spoken beats while requiring
  each continuation to add distinct new information, allowing Nyx to close
  naturally without turning every topic into a fixed four-step routine.
- Added a hybrid audience fast lane: viewer messages can enter the existing
  one-pass Actor stream immediately while Nyx Executive retains ownership of
  the following topic direction.
- Added playback-level audience preemption, bounded complete-sentence speech,
  provider finish-reason auditing, and fail-closed reserved-marker filtering.
- Made Executive proposals provisional until their audio beat completes; grounded
  claims now require accepted event anchors, while corrections can replace an
  active segment without committing the stale route.
- Bound audience corrections and redirects to real audience-event anchors;
  factual corrections must be grounded, and a stale route must close or be
  replaced instead of drifting topics through an ordinary advance.
- Shared a compact recent stage transcript between autonomous and audience turns,
  and cancel the active DashScope task when playback is interrupted so late PCM
  cannot leak into the next reply.
- Expanded solo-show analysis with empty-topic, content typing, grounding,
  correction/redirect, replacement, interruption, and payoff-contract metrics.
- Separated TTS phrase boundaries from true sentence boundaries so commas no
  longer consume the speech budget or leave a reply hanging mid-clause.
- Added recoverable Executive contract normalization, completed-topic cooldown,
  distinct phase gates, and live-show latency/safety/repetition metrics.
- Compact Executive output now has conditional fields and local length limits;
  truncated/invalid JSON is classified without a traceback storm, repeated
  output failures back off, and plans overtaken by audience events are audited
  as superseded rather than runtime failures.
- Audience Actor requests now receive a small public stage brief instead of
  private planning motivation, payoff, timestamps, branches, and identifiers.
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
