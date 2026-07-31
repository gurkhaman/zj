{
  description = "Project-centric Zellij session picker";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";

  outputs =
    { self, nixpkgs }:
    let
      systems = [
        "x86_64-linux"
        "aarch64-linux"
        "aarch64-darwin"
      ];
      forAllSystems = nixpkgs.lib.genAttrs systems;
      packageFor =
        system:
        let
          pkgs = import nixpkgs { inherit system; };
        in
        pkgs.python3Packages.buildPythonApplication {
          pname = "zellij-jump";
          version = "0.1.0";
          pyproject = true;
          src = ./.;

          build-system = [ pkgs.python3Packages.setuptools ];
          nativeBuildInputs = [ pkgs.makeWrapper ];

          checkPhase = ''
            runHook preCheck
            ${pkgs.python3.interpreter} -m unittest discover -s tests -v
            runHook postCheck
          '';

          postFixup = ''
            wrapProgram "$out/bin/zj" \
              --prefix PATH : ${
                pkgs.lib.makeBinPath [
                  pkgs.zellij
                  pkgs.zoxide
                  pkgs.fzf
                  pkgs.fd
                ]
              }
          '';

          meta = {
            description = "Jump between project-centric Zellij sessions";
            homepage = "https://github.com/gurkhaman/zj";
            license = pkgs.lib.licenses.mit;
            mainProgram = "zj";
            platforms = pkgs.lib.platforms.unix;
          };
        };
    in
    {
      packages = forAllSystems (system: {
        default = packageFor system;
      });

      apps = forAllSystems (system: {
        default = {
          type = "app";
          program = "${self.packages.${system}.default}/bin/zj";
          meta.description = "Jump between project-centric Zellij sessions";
        };
      });

      checks = forAllSystems (system: {
        unittest = self.packages.${system}.default;
      });
    };
}
