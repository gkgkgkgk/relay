{ pkgs ? import (builtins.getFlake "nixpkgs").outPath {} }:
let
  python = pkgs.python3.withPackages (p: [ p.pygobject3 p.mistune ]);
  voiceModel = pkgs.fetchurl {
    url = "https://huggingface.co/ggerganov/whisper.cpp/resolve/5359861c739e955e79d9a303bcbc70fb988958b1/ggml-tiny.en.bin";
    hash = "sha256-kh5M+Ghv3Zk9zQgaXaW2w2W/3hFi5ysI11rHUomSCx8=";
  };
in pkgs.stdenvNoCC.mkDerivation {
  pname = "relay-terminal";
  version = "0.22.1";
  dontUnpack = true;
  nativeBuildInputs = [ pkgs.wrapGAppsHook4 pkgs.gobject-introspection ];
  buildInputs = [ pkgs.gtk4 pkgs.vte-gtk4 pkgs.gdk-pixbuf pkgs.librsvg ];
  installPhase = ''
    mkdir -p $out/bin
    makeWrapper ${python}/bin/python3 $out/bin/relay-python \
      --set-default RELAY_VOICE_MODEL "${voiceModel}" \
      --set RELAY_WHISPER "${pkgs.whisper-cpp}/bin/whisper-cli" \
      --set RELAY_RECORDER "${pkgs.pipewire}/bin/pw-record"
  '';
}
