# The componentized CPython guest kernel: what `make kernel` writes to
# bin/kernel.wasm, built in the nix sandbox.
{ lib, stdenv, python314, fetchurl, autoPatchelfHook, version }:

let
  root = ../.;

  # componentize-py is not in nixpkgs. Its version, wheel url and hash
  # come from uv.lock, so nix builds with the tool `uv sync` installs.
  locked = lib.findFirst (p: p.name == "componentize-py")
    (throw "uv.lock has no componentize-py") (lib.importTOML ../uv.lock).package;
  platformTag = {
    x86_64-linux = "manylinux_2_28_x86_64";
    aarch64-linux = "manylinux_2_28_aarch64";
    x86_64-darwin = "macosx_10_12_x86_64";
    aarch64-darwin = "macosx_11_0_arm64";
  }.${stdenv.hostPlatform.system};
  wheel = lib.findFirst (w: lib.hasInfix platformTag w.url)
    (throw "uv.lock has no componentize-py wheel for ${platformTag}") locked.wheels;

  componentize-py = python314.pkgs.buildPythonPackage {
    pname = "componentize-py";
    inherit (locked) version;
    format = "wheel";
    src = fetchurl {
      inherit (wheel) url;
      sha256 = lib.removePrefix "sha256:" wheel.hash;
    };
    nativeBuildInputs = lib.optional stdenv.hostPlatform.isLinux autoPatchelfHook;
    buildInputs = lib.optional stdenv.hostPlatform.isLinux stdenv.cc.cc.lib;
    doCheck = false;
  };
in
stdenv.mkDerivation {
  pname = "anybao-kernel";
  inherit version;

  src = lib.fileset.toSource {
    inherit root;
    fileset = lib.fileset.unions [ ../runtime/guest ../runtime/wit ];
  };

  # The two commands of the Makefile's bin/kernel.wasm rule.
  # componentize-py asks the `python3` on PATH for its site-packages and
  # puts them on the guest's path; the nix python has a sitecustomize.py
  # there, which would load into the kernel. So no python is on PATH,
  # and componentize-py runs as a module, without its PATH wrapper.
  buildPhase = ''
    runHook preBuild
    ${python314.interpreter} -m compileall -q runtime/guest
    PYTHONPATH=${componentize-py}/${python314.sitePackages} ${python314.interpreter} \
      -c 'import sys; from componentize_py import script; sys.exit(script())' \
      -d runtime/wit -w kernel componentize -p runtime/guest app -o kernel.wasm
    runHook postBuild
  '';

  installPhase = ''
    runHook preInstall
    install -Dm644 kernel.wasm $out/kernel.wasm
    runHook postInstall
  '';

  dontFixup = true;
}
