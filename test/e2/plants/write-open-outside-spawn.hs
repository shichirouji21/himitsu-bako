-- expect: R1-open
module HimitsuBako.Shell.Process (spawn, other) where
import System.Posix.IO (openFd, OpenMode (WriteOnly), defaultFileFlags)
spawn = openFd "x" WriteOnly defaultFileFlags
other = openFd "y" WriteOnly defaultFileFlags
