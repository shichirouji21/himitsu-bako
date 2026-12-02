-- | Store discovery from an explicit environment snapshot (pure).
module HimitsuBako.Location
  ( OsFamily (..)
  , EnvSnapshot (..)
  , StorePaths (..)
  , LocationError (..)
  , resolveStorePaths
  , storeDirName
  , EntrySpelling (..)
  , PathOps
  , posixOps
  , windowsOps
  , nativeOps
  , entrySpelling
  ) where

import HimitsuBako.GoText (goCleanPosix, goCleanWindows, goJoinWindows)
import qualified System.FilePath as Native
import qualified System.FilePath.Posix as Posix
import qualified System.FilePath.Windows as Win

data OsFamily = Linux | Darwin | Windows
  deriving stock (Eq, Show)

-- | Environment values that influence the store location. Empty values
-- are treated as unset, as Go's @os.Getenv@ does.
data EnvSnapshot = EnvSnapshot
  { envSecretStoreDir :: Maybe FilePath
  , envXdgConfigHome :: Maybe FilePath
  , envHome :: Maybe FilePath
  , envAppData :: Maybe FilePath
  }
  deriving stock (Eq, Show)

data StorePaths = StorePaths
  { storeRoot :: FilePath
  , storeSecretsDir :: FilePath
  , storeIdentityFile :: FilePath
  , storeRecipientFile :: FilePath
  }
  deriving stock (Eq, Show)

data LocationError
  = NeitherXdgNorHome
  | XdgConfigHomeRelative
  | HomeUndefined
  | AppDataUndefined
  deriving stock (Eq, Show)

storeDirName :: FilePath
storeDirName = "himitsu-bako"

resolveStorePaths :: OsFamily -> EnvSnapshot -> Either LocationError StorePaths
resolveStorePaths family env = do
  -- The root is cleaned like every path inside it (Go's filepath.Join
  -- cleaned the file paths but not the directory it created and chmodded),
  -- so the directory that is checked and the directory that receives the
  -- files are one and the same.
  root <- case nonEmpty (envSecretStoreDir env) of
    Just dir -> Right (clean dir)
    Nothing -> (`join` storeDirName) <$> userConfigDir
  pure
    StorePaths
      { storeRoot = root
      , storeSecretsDir = join root "secrets"
      , storeIdentityFile = join root "identity.txt"
      , storeRecipientFile = join root "recipient.txt"
      }
  where
    nonEmpty = \case
      Just "" -> Nothing
      other -> other
    userConfigDir = case family of
      Linux -> case nonEmpty (envXdgConfigHome env) of
        Just xdg
          | take 1 xdg == "/" -> Right xdg
          | otherwise -> Left XdgConfigHomeRelative
        Nothing -> case nonEmpty (envHome env) of
          Just home -> Right (home ++ "/.config")
          Nothing -> Left NeitherXdgNorHome
      Darwin -> maybe (Left HomeUndefined) (Right . (++ "/Library/Application Support")) (nonEmpty (envHome env))
      Windows -> maybe (Left AppDataUndefined) Right (nonEmpty (envAppData env))
    -- Go's filepath.Join: on Windows a root ending in a colon (a bare
    -- drive) keeps its children relative to that drive's current
    -- directory, as Go 1.1.0 did.
    join a b = if family == Windows then goJoinWindows [a, b] else goCleanPosix (a ++ "/" ++ b)
    clean = if family == Windows then goCleanWindows else goCleanPosix

-- | How a managed directory path names its directory entry (pure, for
-- either path syntax). A trailing separator or "/." would make the system
-- follow a symbolic link at the entry, so they are removed; a path with
-- no entry name of its own ("." or ".." last, a root such as "/" or
-- "C:\\", or a bare drive "C:", the current directory of that drive) is
-- resolved completely.
data EntrySpelling
  = ResolveFully FilePath
  | EntryItself FilePath
  deriving stock (Eq, Show)

data PathOps = PathOps
  { opsHasTrailing :: FilePath -> Bool
  , opsDropTrailing :: FilePath -> FilePath
  , opsFileName :: FilePath -> FilePath
  , opsDirectory :: FilePath -> FilePath
  }

posixOps, windowsOps, nativeOps :: PathOps
posixOps = PathOps Posix.hasTrailingPathSeparator Posix.dropTrailingPathSeparator Posix.takeFileName Posix.takeDirectory
windowsOps = PathOps Win.hasTrailingPathSeparator Win.dropTrailingPathSeparator Win.takeFileName Win.takeDirectory
nativeOps = PathOps Native.hasTrailingPathSeparator Native.dropTrailingPathSeparator Native.takeFileName Native.takeDirectory

entrySpelling :: PathOps -> FilePath -> EntrySpelling
entrySpelling ops p0 = case strip p0 of
  s
    | null s -> ResolveFully "."
    | opsFileName ops s `elem` [".", "..", ""] -> ResolveFully s
    | otherwise -> EntryItself s
  where
    strip p
      | length p > 1 && opsHasTrailing ops p
      , let p' = opsDropTrailing ops p
      , p' /= p =
          strip p'
      | opsFileName ops p == "." && opsDirectory ops p /= p && p /= "." = strip (opsDirectory ops p)
      | otherwise = p
