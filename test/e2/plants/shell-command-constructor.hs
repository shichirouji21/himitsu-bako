-- expect: R2-shell
module HimitsuBako.Shell.Process (spawn) where
import System.Process (CmdSpec (ShellCommand), CreateProcess (..), createProcess, proc)
spawn c = createProcess (proc "x" []) {cmdspec = ShellCommand c}
