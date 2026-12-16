-- A clean platform module (stand-in for the product's): the one reader of System.Info.
module HimitsuBako.Shell.Platform (currentPlatform) where

import System.Info (os)

import HimitsuBako.Core.Location (Platform (..))

currentPlatform :: Platform
currentPlatform = if os == "darwin" then MacOS else Linux
