# anyrt, the anybao runtime, with the guest kernel embedded: what
# `make runtime` builds. The crate version is the release version
# (runtime/Cargo.toml); the tests stay in CI.
{ lib, rustPlatform, kernel }:

let
  root = ../.;
  cargoToml = lib.importTOML ../runtime/Cargo.toml;
  # The files the release archive carries beside the binary
  # (.github/workflows/release.yml, "package").
  notices = [
    ../LICENSE
    ../THIRD_PARTY_NOTICES.md
    ../licenses
    ../runtime/guest/licenses
    ../runtime/guest/VENDORED.md
  ];
in
rustPlatform.buildRustPackage {
  pname = "anyrt";
  inherit (cargoToml.package) version;

  src = lib.fileset.toSource {
    inherit root;
    fileset = lib.fileset.unions ([
      ../runtime/Cargo.toml
      ../runtime/Cargo.lock
      ../runtime/src
      ../runtime/crates
      ../runtime/wit
      ../anybao.toml
    ] ++ notices);
  };

  cargoRoot = "runtime";
  buildAndTestSubdir = "runtime";
  cargoLock.lockFile = ../runtime/Cargo.lock;

  # runner.rs embeds ../bin/kernel.wasm (include_bytes!, ADR-009 §4)
  preBuild = ''
    install -Dm644 ${kernel}/kernel.wasm bin/kernel.wasm
  '';

  doCheck = false;

  # The prod host config (overlay space ids + their public guest
  # invites, no secrets): the default config of `nix run .#bao` and of
  # the NixOS module.
  postInstall = ''
    install -Dm644 anybao.toml $out/share/anybao/anybao.toml
    doc=$out/share/doc/anyrt
    install -Dm644 -t $doc LICENSE THIRD_PARTY_NOTICES.md
    cp -R licenses $doc/licenses
    install -Dm644 -t $doc/runtime/guest runtime/guest/VENDORED.md
    cp -R runtime/guest/licenses $doc/runtime/guest/licenses
  '';

  meta = {
    description = cargoToml.package.description;
    homepage = "https://github.com/anyproto/anybao";
    license = lib.licenses.mit;
    mainProgram = "anyrt";
    platforms = [ "x86_64-linux" "aarch64-linux" "x86_64-darwin" "aarch64-darwin" ];
  };
}
