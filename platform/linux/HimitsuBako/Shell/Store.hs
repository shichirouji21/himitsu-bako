-- | Where a command gets the store's identity: on Linux from identity.txt, as
-- in every version before. This is the only module that publishes a plaintext
-- identity (W2). The macOS form of the module has the same interface.
module HimitsuBako.Shell.Store
  ( Identity
  , identityKey
  , forUse
  , forSave
  , withoutRecords
  , saveRecipient
  , stillThere
  , identityCommand
  ) where

import Data.ByteString (ByteString)
import qualified Data.ByteString.Char8 as BC (pack)

import HimitsuBako.Core.Args (IdentityCommand)
import HimitsuBako.Core.Error (AppError (..))
import HimitsuBako.Core.Identity (KeyLine)
import HimitsuBako.Core.Location (StoreLayout (..))
import HimitsuBako.Shell.Age (Age, AgeKeygen, generateKey)
import HimitsuBako.Shell.Command (App, Ctx (..), failWith, guard, orFail, say)
import HimitsuBako.Shell.Files (Published (..), publishIdentity, writeRecipient)
import HimitsuBako.Shell.Plain (loadPlain, plainForSave)

newtype Identity = Identity KeyLine

identityKey :: Identity -> KeyLine
identityKey (Identity k) = k

-- | For reveal, rename and delete.
forUse :: Ctx -> StoreLayout -> App Identity
forUse _ st = Identity <$> loadPlain st

-- | For a save, which creates the identity of a new store.
forSave :: Ctx -> StoreLayout -> Age -> AgeKeygen -> App Identity
forSave ctx st _ keygen = plainForSave st >>= fmap Identity . maybe create pure
  where
    create = do
      say ctx (BC.pack "Creating local age identity at " <> identityFile st <> BC.pack "\n")
      key <- generateKey (cSpawner ctx) keygen `orFail` AgeFailed
      published <- publishIdentity (guard ctx) st key `orFail` IdentityWrite
      case published of
        PublishedOurs -> pure key
        FoundTheirs -> loadPlain st

-- | Before a reading command says that a store has no secrets yet.
withoutRecords :: StoreLayout -> App ()
withoutRecords _ = pure ()

-- | recipient.txt for the identity that a save uses (W3).
saveRecipient :: StoreLayout -> Identity -> ByteString -> IO (Either (Either ByteString ByteString) ())
saveRecipient st _ = writeRecipient st

-- | Directly before a save commits its record. Left: why it must not.
stillThere :: StoreLayout -> Identity -> IO (Either ByteString ())
stillThere _ _ = pure (Right ())

-- | The commands on the identity. Their flags are not defined here, so none
-- arrives.
identityCommand :: Ctx -> StoreLayout -> IdentityCommand -> App ()
identityCommand _ _ _ = failWith Internal
