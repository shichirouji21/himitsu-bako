# Throwaway spikes for plan questions Q5 and Q7 (cp-baseline); not product code.
{ pkgs }:
pkgs.runCommand "hb-spike" { nativeBuildInputs = [ pkgs.haskellPackages.ghc ]; } ''
  mkdir -p $out/bin build
  cp ${../test/spikes/Spike.hs} build/Spike.hs
  cd build
  ghc -O1 -threaded -rtsopts=ignoreAll -o $out/bin/hb-spike Spike.hs
''
