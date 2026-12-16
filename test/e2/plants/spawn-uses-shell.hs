-- expect: R2-shell
module HimitsuBako.Shell.Process (spawn) where
import System.Process (createProcess, shell)
spawn c = createProcess (shell c)
