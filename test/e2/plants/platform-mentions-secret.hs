-- expect: platform-secret
module HimitsuBako.Shell.Platform (currentPlatform, keyFor) where
import System.Info (os)
import HimitsuBako.Core.Location (Platform (..))
import HimitsuBako.Core.Identity (KeyLine)
currentPlatform :: Platform
currentPlatform = if os == "darwin" then MacOS else Linux
keyFor :: KeyLine -> Platform
keyFor _ = currentPlatform
