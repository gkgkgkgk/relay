{ pkgs ? import (builtins.getFlake "nixpkgs").outPath {} }:
let
  runtime = import ./default.nix { inherit pkgs; };
  desktop = pkgs.makeDesktopItem {
    name = "dev.relay.Terminal";
    desktopName = "Relay";
    comment = "Project terminals and agent chats";
    exec = "relay %F";
    icon = "dev.relay.Terminal";
    categories = [ "System" "TerminalEmulator" "Development" ];
    terminal = false;
  };
in pkgs.runCommand "relay-0.19.0" { nativeBuildInputs = [ pkgs.makeWrapper ]; } ''
  mkdir -p $out/{bin,lib/relay}
  cp ${./app.py} $out/lib/relay/app.py
  cp ${./chats.py} $out/lib/relay/chats.py
  cp ${./actions.py} $out/lib/relay/actions.py
  cp ${./motion.py} $out/lib/relay/motion.py
  cp ${./dictation.py} $out/lib/relay/dictation.py
  cp ${./fx.py} $out/lib/relay/fx.py
  cp ${./approvals.py} $out/lib/relay/approvals.py
  cp ${./usage.py} $out/lib/relay/usage.py
  cp ${./interface.py} $out/lib/relay/interface.py
  cp ${./attachments.py} $out/lib/relay/attachments.py
  cp ${./agy_prompt.py} $out/lib/relay/agy_prompt.py
  cp ${./archive.py} $out/lib/relay/archive.py
  cp ${./activity.py} $out/lib/relay/activity.py
  cp ${./preview.py} $out/lib/relay/preview.py
  cp ${./style.css} $out/lib/relay/style.css
  cp -r ${./icons} $out/lib/relay/icons
  cp -r ${./bin} $out/lib/relay/bin
  mkdir -p $out/share
  cp -r ${desktop}/share/applications $out/share/
  install -Dm644 ${./icons/relay.svg} $out/share/icons/hicolor/scalable/apps/dev.relay.Terminal.svg
  makeWrapper ${runtime}/bin/relay-python $out/bin/relay --add-flags "$out/lib/relay/app.py"
''
