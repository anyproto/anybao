# Run anybao with nix

The flake packages the runtime and brings the `any` server with it, so a
NixOS machine runs a chosen version of both without a checkout.

| output | what |
|---|---|
| `packages.<system>.anyrt` (also `default`) | the `anyrt` binary with the kernel embedded; the prod `anybao.toml` at `share/anybao/anybao.toml` |
| `packages.<system>.bao` | `anyrt serve` with that prod config; blobs go to `$XDG_STATE_HOME/anybao/traces` |
| `packages.<system>.kernel` | `kernel.wasm` alone |
| `packages.<system>.any` | the `any` server from the flake input `any` (Linux) |
| `nixosModules.default` | `services.anybao` and `services.any`: both as systemd services |

The package builds what `make runtime` builds, from the same pins:
`rust-toolchain.toml`, `runtime/Cargo.lock`, and the `componentize-py`
wheel that `uv.lock` names. It does not run the tests.

## Run a version

The flake reference names the version. Use a tag or a commit:

```sh
nix run github:anyproto/anybao/<tag or commit>#anyrt -- --help
nix run github:anyproto/anybao/<tag or commit>#bao -- --addr http://127.0.0.1:2046
nix run github:anyproto/anybao/<tag or commit>#any -- run
```

A tag or commit works when its `flake.nix` has these outputs. A commit
that is not on GitHub comes from another machine over ssh:

```sh
nix run 'git+ssh://<host>/<path to the checkout>?rev=<commit>#anyrt' -- --help
```

`bao` passes its arguments to `anyrt serve`. Give it `--addr` when the
`any` server is not on `http://127.0.0.1:7001`: `any run` listens on
`127.0.0.1:2046` unless it gets `--addr`.

## Choose the any server version

`flake.lock` pins the `any` input. Override it for one command:

```sh
nix run github:anyproto/anybao/<tag or commit>#any \
  --override-input any github:anyproto/any/<tag or commit> -- version
```

## NixOS service

Add the flake to the system's inputs. The second line is optional: it
replaces the pinned `any` server.

```nix
{
  inputs.anybao.url = "github:anyproto/anybao/<tag or commit>";
  inputs.anybao.inputs.any.url = "github:anyproto/any/<tag or commit>";
}
```

Import the module and enable the two services:

```nix
{
  imports = [ inputs.anybao.nixosModules.default ];

  services.any.enable = true;      # the any server, 127.0.0.1:2046, data in /var/lib/any
  services.anybao.enable = true;   # anyrt serve against that server
}
```

To change the version, change the tag or commit in the input and
rebuild the system. systemd restarts each service when it exits.

| option | default | meaning |
|---|---|---|
| `services.anybao.addr` | the `services.any` address when that service is on, else `http://127.0.0.1:7001` | the `any` server bao serves |
| `services.anybao.configFile` | the prod `anybao.toml` of the package | the host config (ADR-009 §1) |
| `services.anybao.controlPort` | `null`: the config file's value, 7010 without one | the localhost control API |
| `services.anybao.secretsFile` | `null` | a dotenv file of secret seeds, passed as `--secrets-file`; it stays outside the nix store |
| `services.anybao.package` | this flake's `anyrt` | the runtime to run |
| `services.anybao.extraArgs` | `[ ]` | more arguments for `anyrt serve` |
| `services.any.addr` | `127.0.0.1:2046` | the bind address |
| `services.any.configFile` | `null`: the prod network | a `config.yaml` for `any run` |
| `services.any.package` | the `any` input's package | the server to run |
| `services.any.extraArgs` | `[ ]` | more arguments for `any run` |

State: the account in `/var/lib/any`, the blob store in
`/var/lib/anybao/traces`, the kernel compile cache in
`/var/cache/anybao`. The traces are in the `any` server's local store.

### First start

The `any` service starts without an account, and bao waits for one.
Sign in once; the `any` and `anyrt` commands are on the system `PATH`:

```sh
any --addr 127.0.0.1:2046 auth login --mnemonic-stdin   # restore an account; without the flag: a new one
anyrt bootstrap --addr http://127.0.0.1:2046            # only for an account with no agent space
```

On an account that runs bao on another device, the bao role stays on
that device until you move it (ADR-015).

### Manage

```sh
systemctl status any anybao
journalctl -u anybao -f
systemctl restart anybao
anyrt trace ls --addr http://127.0.0.1:2046 --program toolcaller
```

## Build on one machine, run on another

`nix copy` moves a finished build, so the second machine compiles
nothing:

```sh
nix copy --to ssh://<host> github:anyproto/anybao/<tag or commit>#anyrt
```

## When a pin moves

- `runtime/Cargo.lock` and `uv.lock` are read by the build: no hash to
  update. A git dependency in `Cargo.lock` needs an `outputHashes` entry
  in `nix/anyrt.nix`.
- A file that the runtime embeds at compile time from outside
  `runtime/src` (`include_str!`, `include_bytes!`, the WIT directory)
  must be in the file set of `nix/anyrt.nix`.
- `nix flake update any` moves the `any` server pin.
