-- expect: R1-null
module HimitsuBako.Shell.Process (spawn) where
import System.Posix.IO (openFd, OpenMode (WriteOnly), defaultFileFlags)
spawn = openFd "/dev/null" WriteOnly defaultFileFlags >> openFd "/tmpx/log" WriteOnly defaultFileFlags
