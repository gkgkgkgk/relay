{ pkgs ? import (builtins.getFlake "nixpkgs").outPath {} }:
let
  runtime = import ./default.nix { inherit pkgs; };
  # The package sources, without bytecode caches from local runs.
  source = builtins.path {
    name = "relay-source";
    path = ./src/relay;
    filter = path: type: baseNameOf path != "__pycache__";
  };
  desktop = pkgs.makeDesktopItem {
    name = "dev.relay.Terminal";
    desktopName = "Relay";
    comment = "Project terminals and agent chats";
    exec = "relay %F";
    icon = "dev.relay.Terminal";
    categories = [ "System" "TerminalEmulator" "Development" ];
    terminal = false;
    # Under X11 the window's class names its desktop entry, and so its icon.
    startupWMClass = "dev.relay.Terminal";
  };
in pkgs.runCommand "relay-0.26.0" { nativeBuildInputs = [ pkgs.makeWrapper ]; } ''
  mkdir -p $out/{bin,lib/python} $out/share
  cp -r ${source} $out/lib/python/relay
  cp -r ${desktop}/share/applications $out/share/
  install -Dm644 ${./src/relay/icons/relay.svg} $out/share/icons/hicolor/scalable/apps/dev.relay.Terminal.svg
  makeWrapper ${runtime}/bin/relay-python $out/bin/relay --add-flags "$out/lib/python/relay/__main__.py"
''
