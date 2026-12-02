# The production wrapper (flake lib.mkHimitsuBakoWith) built over a
# controlled tool closure: the official age plus substitute Wayland
# clipboard tools that read and write $FAKE_CLIP and log every call with a
# "packaged-" prefix to $FAKE_LOG. Used only by the isolated harness.
#
#   nix build --impure --expr 'import ./tests/package/controlled.nix {}'
{ flake ? builtins.getFlake (toString ../..), system ? builtins.currentSystem }:
let
  pkgs = flake.inputs.nixpkgs.legacyPackages.${system};
  cat = "${pkgs.coreutils}/bin/cat";
  substitutes = pkgs.runCommand "himitsu-bako-controlled-clipboard" { } ''
    mkdir -p $out/bin
    cat > $out/bin/wl-copy <<EOF
    #!${pkgs.runtimeShell}
    echo "packaged-wl-copy" >> "\$FAKE_LOG"
    exec ${cat} > "\$FAKE_CLIP"
    EOF
    cat > $out/bin/wl-paste <<EOF
    #!${pkgs.runtimeShell}
    echo "packaged-wl-paste \$*" >> "\$FAKE_LOG"
    exec ${cat} "\$FAKE_CLIP"
    EOF
    chmod +x $out/bin/wl-copy $out/bin/wl-paste
  '';
in
flake.lib.mkHimitsuBakoWith pkgs [ pkgs.age substitutes ]
