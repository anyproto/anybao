.PHONY: api-drift kernel runtime runtime-shell runtime-check test test-runtime test-integration lint licenses-check model-check test-model

# Componentized CPython guest (runtime/guest + runtime/wit -> bin/kernel.wasm).
# ~1.4s build; the guest tests need it. Artifact is gitignored.
kernel: bin/kernel.wasm

# compileall first: from a tree without .pyc files the pre-init snapshot
# keeps the compiler's heap (+2 MB today, +25 MB with pypdf; ADR-031 §7)
bin/kernel.wasm: runtime/guest/app.py runtime/wit/kernel.wit
	mkdir -p bin
	uv run python -m compileall -q runtime/guest
	uv run componentize-py -d runtime/wit -w kernel componentize -p runtime/guest app -o bin/kernel.wasm

# The Rust runtime (runtime/target/release/anyrt). The kernel wasm is
# EMBEDDED into the binary (include_bytes!, ADR-009 §4), so the cargo
# build needs bin/kernel.wasm to exist first.
runtime: kernel
	cargo build --release --manifest-path runtime/Cargo.toml

# Same binary WITH shell effects (`sh.*`/`fs.*` syscalls + the `bash`
# tool, ADR-024 §6). Off by default so any-ui's path dependency never
# ships a shell; this is the build a coding bao runs.
runtime-shell: kernel
	cargo build --release --features shell --manifest-path runtime/Cargo.toml

api-drift: runtime      ## vendored openapi vs coverage manifest (nonzero on drift)
	./runtime/target/release/anyrt drift

runtime-check: kernel     ## clippy + fmt gate for runtime/ (both feature sets, every workspace crate)
	cargo clippy --workspace --manifest-path runtime/Cargo.toml -- -D warnings
	cargo clippy --features shell --manifest-path runtime/Cargo.toml -- -D warnings
	cargo fmt --all --manifest-path runtime/Cargo.toml --check

# Runtime unit tests for one feature set: `make test-runtime` (default
# features) or `make test-runtime FEATURES=shell` (the shell effects +
# their tests, ADR-024). CI runs both legs; `test` below runs the shell
# one, the superset.
test-runtime: kernel
	cargo test $(if $(FEATURES),--features $(FEATURES)) --manifest-path runtime/Cargo.toml
	cargo test -p anyrt-triggers --manifest-path runtime/Cargo.toml

# The trigger model (ADR-037): runtime/model/spec/triggers.qnt. Both
# targets need the `quint` CLI (the flake's dev shell has it; CI installs
# the same version from npm) and a JDK for the exhaustive checker.
MODEL_SPEC := runtime/model/spec/triggers.qnt
MODEL_SAMPLES ?= 20000
QUINT_TLC := quint verify $(MODEL_SPEC) --backend tlc --invariant safety

# The model on its own: types, the scripted tests (the 2026-12-09
# incident among them), random simulation, then TLC over every state of
# the two bounded models. The last line is the model's own regression
# test: the whole-record design MUST violate the invariants.
model-check:    ## the Quint model: typecheck, tests, simulation, exhaustive check
	quint typecheck $(MODEL_SPEC)
	quint test $(MODEL_SPEC)
	quint run $(MODEL_SPEC) --invariant safety --max-samples $(MODEL_SAMPLES) --max-steps 30
	$(QUINT_TLC) --init init --step stepFromStart
	$(QUINT_TLC) --init initAdopted --step stepFromAdopted
	@echo "the whole-record design must violate the invariants:"
	$(QUINT_TLC) --init initAdoptedWholeRecord --step stepFromAdopted 2>&1 | grep -F '[violation]'

# The model against the code: quint-connect replays random traces of
# the spec through `anyrt_triggers::machine::Device`; the pinned seeds
# of runtime/model/seeds.txt and the spec's scripted runs are replayed
# too, and a machine with a known fault must fail. A failure prints the
# seed; rerun with `QUINT_SEED=<seed> make test-model`. More random
# batches: `MODEL_BATCHES=40 make test-model` (the nightly workflow).
test-model:     ## replay the Quint model against the Rust state machine
	cargo fmt --manifest-path runtime/model/Cargo.toml --check
	cargo clippy --all-targets --manifest-path runtime/model/Cargo.toml -- -D warnings
	cargo test --manifest-path runtime/model/Cargo.toml

# Full offline suite: build the kernel, cargo unit tests, the trigger
# model and its replay, then the guest-module + wire pytest (rt_e2e
# needs the release binary — build it with `make runtime` first).
test: kernel
	$(MAKE) test-runtime FEATURES=shell
	$(MAKE) model-check test-model
	uv run pytest

# Integration tests against a real any server. They create a space per
# test, so ANYBAO_TEST_SERVER is required and must name a SCRATCH server
# (`any run --data-dir <scratch> --addr 127.0.0.1:<port>`); without it the
# run aborts. Validates the wire contract offline fakes can't.
test-integration: kernel
	uv run pytest -m integration

lint: runtime-check
	uv run ruff check .

licenses-check:
	uv run --locked python tools/check_licenses.py
