//! The Quint model of trigger ownership (ADR-037): `spec/triggers.qnt`.
//! This crate holds no code of its own — `tests/replay.rs` replays the
//! model's traces against the `anyrt-triggers` state machine, and the
//! Makefile's `model-check` runs the model's own tests and checkers.
//! Both need the `quint` CLI on PATH (the flake's dev shell has it).
