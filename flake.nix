{
  description = "anybao — agent harness + isolated runtime on top of any";

  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";
    flake-utils.url = "github:numtide/flake-utils";
    # the runtime (runtime/): wasmtime's MSRV outruns nixpkgs' rustc, so
    # the toolchain comes from the overlay, pinned like everything else
    rust-overlay = {
      url = "github:oxalica/rust-overlay";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    # The `any` server, for `nix run .#any` and the NixOS module. It
    # builds with its own nixpkgs pin. Another version:
    # `--override-input any github:anyproto/any/<tag or commit>`.
    any.url = "github:anyproto/any";
  };

  outputs = { self, nixpkgs, flake-utils, rust-overlay, any }:
    flake-utils.lib.eachDefaultSystem (system:
      let
        pkgs = import nixpkgs {
          inherit system;
          overlays = [ rust-overlay.overlays.default ];
        };
        # channel + components come from ./rust-toolchain.toml — the one
        # pin CI and release install too, so the shell never drifts from
        # what the workflows build with
        rustToolchain = pkgs.rust-bin.fromRustupToolchainFile ./rust-toolchain.toml;
        # licenses/README.md pins the notice generator; nixpkgs carries
        # another version, and the output must not depend on the channel
        cargoAbout = pkgs.cargo-about.overrideAttrs (final: prev: {
          version = "0.9.2";
          src = pkgs.fetchFromGitHub {
            owner = "EmbarkStudios";
            repo = "cargo-about";
            tag = final.version;
            hash = "sha256-WtFiY9SsUw063d7+WuPaVdmsOSInd/ElPemY8/oZ1nM=";
          };
          cargoDeps = pkgs.rustPlatform.fetchCargoVendor {
            inherit (final) pname version src;
            hash = "sha256-wd7c8daUHqnmp830KwiGoTwMcwAbhyl3ZP6Psi092kg=";
          };
        });

        # The packages build with the same channel, without the editor
        # components of the dev shell.
        rustChannel = (pkgs.lib.importTOML ./rust-toolchain.toml).toolchain.channel;
        rustMinimal = pkgs.rust-bin.stable.${rustChannel}.minimal;
        kernel = pkgs.callPackage ./nix/kernel.nix {
          version = (pkgs.lib.importTOML ./runtime/Cargo.toml).package.version;
        };
        anyrt = pkgs.callPackage ./nix/anyrt.nix {
          inherit kernel;
          rustPlatform = pkgs.makeRustPlatform { cargo = rustMinimal; rustc = rustMinimal; };
        };
        # `anyrt serve` with the prod config of the package; the blob
        # store goes to the user's state directory, not beside the config
        bao = pkgs.writeShellApplication {
          name = "bao";
          text = ''
            exec ${pkgs.lib.getExe anyrt} serve \
              --config-file ${anyrt}/share/anybao/anybao.toml \
              --traces-dir "''${XDG_STATE_HOME:-$HOME/.local/state}/anybao/traces" \
              "$@"
          '';
        };
      in
      {
        # `nix run github:anyproto/anybao/<tag or commit>#anyrt -- <args>`
        # runs that version; docs/nix.md has the recipes
        packages = {
          inherit anyrt kernel bao;
          default = anyrt;
        } // nixpkgs.lib.optionalAttrs (any ? packages.${system}.any) {
          any = any.packages.${system}.any;
        };

        devShells.default = pkgs.mkShell {
          packages = with pkgs; [
            uv
            python314
            basedpyright   # python LSP (emacs eglot/lsp-mode); resolves the
                           # uv venv via pyrightconfig.json
            ruff           # editor-facing ruff/ruff-lsp (CI uses the uv one)

            rustToolchain  # cargo/rustc/clippy/rustfmt for runtime/
                           # (rustls-only deps — no openssl/pkg-config)

            quint          # the trigger model (runtime/model, ADR-037):
                           # `make model-check` + `make test-model`; brings
                           # the JDK its exhaustive checker (TLC) runs on.
                           # CI installs the same version from npm.

            cargoAbout     # the Rust dependency notices, at the pinned version
                           # (licenses/README.md "Rust dependency updates")
          ];

          # uv manages the workspace venv; keep it from downloading its own
          # interpreter so the environment stays nix-pinned.
          env = {
            UV_PYTHON_DOWNLOADS = "never";
            UV_PYTHON = "python3.14";
          };

          shellHook = ''
            echo "anybao dev shell — uv $(uv --version 2>/dev/null | cut -d' ' -f2), $(python3 --version), $(rustc --version 2>/dev/null)"
          '';
        };
      }) // {
      nixosModules.default = import ./nix/module.nix self any;
    };
}
