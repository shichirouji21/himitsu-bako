-- expect: R1-null
module HimitsuBako.Shell.Process (spawn) where
import System.Posix.IO (openFd, OpenMode (WriteOnly), defaultFileFlags)
spawn p = openFd p WriteOnly defaultFileFlags
