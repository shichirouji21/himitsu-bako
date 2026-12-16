-- expect: re-export
module HimitsuBako.Shell.Files (module System.Posix.Files) where
import System.Posix.Files (setFileMode)
