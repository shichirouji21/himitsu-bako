-- expect: R3
module HimitsuBako.Shell.Signals (other) where
import qualified System.Posix.Signals as S (signalProcess, sigTERM)
other = S.signalProcess S.sigTERM 4242
