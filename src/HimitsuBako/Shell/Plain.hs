-- | The identity in identity.txt (C11, W2, D4, D6), for the stores that have it.
module HimitsuBako.Shell.Plain
  ( loadPlain
  , plainForSave
  ) where

import HimitsuBako.Core.Error (AppError (..))
import HimitsuBako.Core.Identity (IdentityAction (..), IdentityProblem (..), KeyLine, Presence (..), identityAction, readIdentity)
import HimitsuBako.Core.Location (StoreLayout (..))
import HimitsuBako.Shell.Command (App, failWith, io, orFail)
import HimitsuBako.Shell.Files (identityPresence, listRecords, readWhole)

loadPlain :: StoreLayout -> App KeyLine
loadPlain st = do
  content <- readWhole (identityFile st) `orFail` IdentityRead
  case readIdentity content of
    Right k -> pure k
    Left NoIdentity -> failWith (IdentityEmpty (identityFile st))
    Left (InvalidIdentity c) -> failWith (IdentityInvalid (identityFile st) c)

-- | The identity for a save: the existing one, or Nothing when the save may
-- create one (W2), after D4's and D6's refusals (the decision is the core's
-- identityAction).
plainForSave :: StoreLayout -> App (Maybe KeyLine)
plainForSave st = do
  first <- io (identityPresence (identityFile st))
  if first == IdPresent
    then Just <$> loadPlain st
    else do
      paths <- io (listRecords (secretsDir st))
      -- Looked up again after the listing: a concurrent first save is no lost identity.
      second <- if null paths then pure first else io (identityPresence (identityFile st))
      case identityAction first (not (null paths)) second of
        UseExisting -> Just <$> loadPlain st
        CreateNew -> pure Nothing
        RefuseMissing -> failWith (IdentityMissingWithSecrets (identityFile st))
        RefuseDangling -> failWith (IdentityDanglingLink (identityFile st))
