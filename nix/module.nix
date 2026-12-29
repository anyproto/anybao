# NixOS module: bao (`anyrt serve`) as a systemd service. The version is
# the flake revision that provides this module, unless `package` says
# otherwise. It brings `services.any` with it (the `any` input of this
# flake): with that service on, bao serves its account.
self: any:
{ config, lib, pkgs, ... }:

let
  cfg = config.services.anybao;
  anyCfg = config.services.any;
  stateDir = "/var/lib/anybao";
in
{
  imports = [ any.nixosModules.default ];

  options.services.anybao = {
    enable = lib.mkEnableOption "bao, the anybao agent (`anyrt serve`)";

    package = lib.mkOption {
      type = lib.types.package;
      default = self.packages.${pkgs.stdenv.hostPlatform.system}.anyrt;
      defaultText = lib.literalExpression "anybao.packages.\${system}.anyrt";
      description = "The anyrt package to run.";
    };

    addr = lib.mkOption {
      type = lib.types.str;
      default = if anyCfg.enable then "http://${anyCfg.addr}" else "http://127.0.0.1:7001";
      defaultText = lib.literalExpression ''
        if config.services.any.enable then "http://''${config.services.any.addr}" else "http://127.0.0.1:7001"
      '';
      description = "Base url of the `any` server of the account that bao serves.";
    };

    configFile = lib.mkOption {
      type = lib.types.path;
      default = "${cfg.package}/share/anybao/anybao.toml";
      defaultText = lib.literalExpression ''"''${cfg.package}/share/anybao/anybao.toml"'';
      description = ''
        The host config (anybao.toml, ADR-009 §1). The default is the
        prod config of the package: the published agent and connectors
        repo spaces.
      '';
    };

    controlPort = lib.mkOption {
      type = lib.types.nullOr lib.types.port;
      default = null;
      description = "Port of the localhost control API. `null` keeps the value of the config file (7010 when it has none).";
    };

    secretsFile = lib.mkOption {
      type = lib.types.nullOr lib.types.str;
      default = null;
      example = "/run/secrets/anybao.env";
      description = ''
        Path of a dotenv file of secret seeds (`llm.key.anthropic=...`),
        passed as `--secrets-file`. systemd reads it as a credential,
        so root may own it and it never enters the nix store.
      '';
    };

    extraArgs = lib.mkOption {
      type = lib.types.listOf lib.types.str;
      default = [ ];
      example = [ "--agent-name" "bao" ];
      description = "More arguments for `anyrt serve`.";
    };
  };

  config = lib.mkIf cfg.enable {
    # the CLI, for `anyrt bootstrap` and `anyrt trace`
    environment.systemPackages = [ cfg.package ];

    systemd.services.anybao = {
      description = "bao, the anybao agent (anyrt serve)";
      wantedBy = [ "multi-user.target" ];
      wants = [ "network-online.target" ] ++ lib.optional anyCfg.enable "any.service";
      after = [ "network-online.target" ] ++ lib.optional anyCfg.enable "any.service";

      # serve exits when the `any` server is away or the account has no
      # agent space yet: keep trying, with no start limit
      startLimitIntervalSec = 0;

      environment = {
        HOME = stateDir;
        # the wasmtime compile cache of the kernel (ADR-009 §4)
        XDG_CACHE_HOME = "/var/cache/anybao";
      };

      serviceConfig = {
        ExecStart = lib.escapeShellArgs (
          [
            (lib.getExe cfg.package)
            "serve"
            "--config-file" "${cfg.configFile}"
            "--addr" cfg.addr
            # the blob store (ADR-026 §1); the config file may be in
            # the read-only store, so the state never sits beside it
            "--traces-dir" "${stateDir}/traces"
          ]
          ++ lib.optionals (cfg.controlPort != null) [ "--control-port" (toString cfg.controlPort) ]
          ++ lib.optionals (cfg.secretsFile != null) [ "--secrets-file" "%d/secrets" ]
          ++ cfg.extraArgs
        );
        Restart = "always";
        RestartSec = 10;

        DynamicUser = true;
        StateDirectory = "anybao";
        CacheDirectory = "anybao";
        WorkingDirectory = stateDir;
        LoadCredential = lib.optional (cfg.secretsFile != null) "secrets:${cfg.secretsFile}";
      };
    };
  };
}
