-- | Store discovery from an explicit environment snapshot (pure).
module HimitsuBako.Location
  ( OsFamily (..)
  , EnvSnapshot (..)
  , StorePaths (..)
  , LocationError (..)
  , resolveStorePaths
  , storeDirName
  ) where

import HimitsuBako.GoText (goCleanPosix, goCleanWindows)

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
    join a b = clean (a ++ [separator] ++ b)
    separator = if family == Windows then '\\' else '/'
    clean = if family == Windows then goCleanWindows else goCleanPosix
