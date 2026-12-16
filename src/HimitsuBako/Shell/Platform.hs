-- | The platform this build runs on (C6's store location). The only
-- platform-conditional module; it mentions no secret type (E2).
module HimitsuBako.Shell.Platform
  ( currentPlatform
  ) where

import System.Info (os)

import HimitsuBako.Core.Location (Platform (..))

currentPlatform :: Platform
currentPlatform = if os == "darwin" then MacOS else Linux
