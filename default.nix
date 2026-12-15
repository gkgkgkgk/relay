{ pkgs ? import (builtins.getFlake "nixpkgs").outPath {} }:
let
  python = pkgs.python3.withPackages (p: [ p.pygobject3 p.mistune ]);
in pkgs.stdenvNoCC.mkDerivation {
  pname = "relay-terminal";
  version = "0.1.0";
  dontUnpack = true;
  nativeBuildInputs = [ pkgs.wrapGAppsHook4 pkgs.gobject-introspection ];
  buildInputs = [ pkgs.gtk4 pkgs.vte-gtk4 pkgs.gdk-pixbuf pkgs.librsvg ];
  installPhase = ''
    mkdir -p $out/bin
    makeWrapper ${python}/bin/python3 $out/bin/relay-python
  '';
}
