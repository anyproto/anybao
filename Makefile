.PHONY: api-drift kernel runtime runtime-check test test-runtime test-integration lint licenses-check vendored-check price-check schemas schemas-check model-check test-model

# Componentized CPython guest (runtime/guest + runtime/wit -> bin/kernel.wasm).
# ~1.4s build; the guest tests need it. Artifact is gitignored.
kernel: bin/kernel.wasm

# Every guest source, vendored packages included. Directories are listed
# too: deleting a file changes only its directory's mtime.
GUEST_SRC := $(shell find runtime/guest -name __pycache__ -prune -o \( -type d -o -name '*.py' \) -print)

# compileall first: from a tree without .pyc files the pre-init snapshot
# keeps the compiler's heap (+2 MB today, +25 MB with pypdf; ADR-031 §7)
bin/kernel.wasm: $(GUEST_SRC) runtime/wit/kernel.wit uv.lock
	mkdir -p bin
	uv run python -m compileall -q runtime/guest
	uv run componentize-py -d runtime/wit -w kernel componentize -p runtime/guest app -o bin/kernel.wasm

# The Rust runtime (runtime/target/release/anyrt). The kernel wasm is
# EMBEDDED into the binary (include_bytes!, ADR-009 §4), so the cargo
# build needs bin/kernel.wasm to exist first.
runtime: kernel
	cargo build --release --manifest-path runtime/Cargo.toml

api-drift: runtime      ## vendored openapi vs coverage manifest (nonzero on drift)
	./runtime/target/release/anyrt drift

runtime-check: kernel     ## clippy + fmt gate for runtime/ (every workspace crate)
	cargo clippy --workspace --manifest-path runtime/Cargo.toml -- -D warnings
	cargo fmt --all --manifest-path runtime/Cargo.toml --check

# Runtime unit tests.
test-runtime: kernel
	cargo test --workspace --manifest-path runtime/Cargo.toml

# The trigger model (ADR-037): runtime/model/spec/triggers.qnt. Both
# targets need the `quint` CLI (the flake's dev shell has it; CI installs
# the same version from npm) and a JDK for the exhaustive checker.
MODEL_SPEC := runtime/model/spec/triggers.qnt
MODEL_SAMPLES ?= 20000
QUINT_TLC := quint verify $(MODEL_SPEC) --backend tlc --invariant safety

# The model on its own: types, the scripted tests (the 2026-12-09
# incident among them), random simulation, then TLC over every state of
# the bounded models. The last lines are the model's own regression
# test: the whole-record design and the self-claiming design MUST
# violate the invariants.
model-check:    ## the Quint model: typecheck, tests, simulation, exhaustive check
	quint typecheck $(MODEL_SPEC)
	quint test $(MODEL_SPEC)
	quint run $(MODEL_SPEC) --invariant safety --max-samples $(MODEL_SAMPLES) --max-steps 30
	$(QUINT_TLC) --init init --step stepFromStart
	$(QUINT_TLC) --init initAdopted --step stepFromAdopted
	$(QUINT_TLC) --init initNew --step stepElection
	$(QUINT_TLC) --init initNoHolder --step stepElection
	@echo "the whole-record design must violate the invariants:"
	$(QUINT_TLC) --init initAdoptedWholeRecord --step stepFromAdopted 2>&1 | grep -F '[violation]'
	@echo "the self-claiming design must violate the invariants:"
	$(QUINT_TLC) --init initNoHolder --step stepElectionSelfClaim 2>&1 | grep -F '[violation]'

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
	$(MAKE) test-runtime
	$(MAKE) model-check test-model
	uv run pytest

# Integration tests against a real any server. They create a space per
# test, so ANYBAO_TEST_SERVER is required and must name a SCRATCH server
# (`any run --data-dir <scratch> --addr 127.0.0.1:<port>`); without it the
# run aborts. Validates the wire contract offline fakes can't.
test-integration: kernel
	uv run pytest -m integration

lint: runtime-check schemas-check
	uv run ruff check .

# The reply-item schemas (ADR-005 §1.8): schemas/<repo>/*.json ->
# repos/<repo>/programs/schemas@v1.py, checked in because programs
# deploy from the tree.
schemas:        ## compile the JSON Schemas into the schemas@v1 programs
	uv run --locked python tools/gen_schemas.py

schemas-check:  ## fail when a generated schemas@v1 program is stale
	uv run --locked python tools/gen_schemas.py --check

licenses-check:
	uv run --locked python tools/check_licenses.py

# vendored guest packages vs their wheels, PyPI, OSV and their GitHub
# advisories (network); CI runs it on pull requests and before a release
vendored-check:
	uv run --locked python tools/check_vendored.py

# the model price rows vs models.dev and LiteLLM's list (network); CI
# runs it on pull requests, not required
price-check:
	uv run --locked python tools/check_prices.py
