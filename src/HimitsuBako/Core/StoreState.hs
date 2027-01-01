-- | The states of a store on macOS, where its identity can be a plaintext file
-- (identity.txt) or a protected one (identity.enclave), and what each command
-- does in each of them. Pure: what was seen is data.
module HimitsuBako.Core.StoreState
  ( Look (..)
  , Listing (..)
  , StoreState (..)
  , storeState
  , Operation (..)
  , Action (..)
  , action
  ) where

import qualified Data.ByteString.Char8 as BC (pack)
import Data.Maybe (fromMaybe)

import HimitsuBako.Core.Error (OsError (..), OsErrorKind (..))

-- | One name in the store directory: any entry counts, readable or not, a
-- link to nothing included. A look that fails is not an absence.
data Look = Missing | There | NoLook OsError
  deriving (Eq, Show)

-- | Whether secrets/ has records; a missing directory has none. A listing
-- that fails is not an empty one.
data Listing = NoRecords | Records | NoListing OsError
  deriving (Eq, Show)

data StoreState
  = Empty
  | Legacy
  | Protected
  | Both
  | Lost  -- ^ records, and no identity
  | Unclear OsError
  deriving (Eq, Show)

-- | The looks at identity.txt and identity.enclave, in that order: a migration
-- publishes the second before it removes the first, so it never looks like a
-- store without an identity. Only when neither is there, the listing and both
-- looks again after it, so that an identity which another command created in the
-- meantime is found before its records are called lost.
storeState :: (Look, Look) -> Maybe (Listing, (Look, Look)) -> StoreState
storeState first later = fromMaybe withoutIdentity (identities first)
  where
    withoutIdentity = case later of
      Nothing -> Unclear (OsError (BC.pack "list") (BC.pack "secrets") (BC.pack "not done") OtherOs)
      Just (listing, second) -> fromMaybe (byRecords listing) (identities second)
    byRecords NoRecords = Empty
    byRecords Records = Lost
    byRecords (NoListing e) = Unclear e

identities :: (Look, Look) -> Maybe StoreState
identities looks = case looks of
  (NoLook e, _) -> Just (Unclear e)
  (_, NoLook e) -> Just (Unclear e)
  (There, There) -> Just Both
  (There, Missing) -> Just Legacy
  (Missing, There) -> Just Protected
  (Missing, Missing) -> Nothing

data Operation
  = Use  -- ^ reveal, rename, delete
  | Save
  | Migrate
  | Backup
  | Restore
  deriving (Eq, Show)

data Action
  = AsBefore  -- ^ with identity.txt, as before there were protected identities
  | Unprotect  -- ^ one authorization for the protected identity
  | Provision  -- ^ a new, protected identity
  | MigrateNow
  | FinishMigration
  | AlreadyProtected
  | RestoreNew  -- ^ into a store without records
  | RestoreLost  -- ^ only an identity that opens a record
  | RefuseNothing  -- ^ there is no identity yet
  | RefuseIdentity  -- ^ there is one, and none is ever replaced
  | RefuseBoth
  | RefuseLost
  | RefuseUnclear OsError
  deriving (Eq, Show)

action :: Operation -> StoreState -> Action
action op st = case (st, op) of
  (Unclear e, _) -> RefuseUnclear e
  (Empty, Use) -> AsBefore  -- without records a reading command ends before it needs an identity
  (Empty, Save) -> Provision
  (Empty, Restore) -> RestoreNew
  (Empty, _) -> RefuseNothing
  (Legacy, Migrate) -> MigrateNow
  (Legacy, Restore) -> RefuseIdentity
  (Legacy, _) -> AsBefore
  (Protected, Migrate) -> AlreadyProtected
  (Protected, Restore) -> RefuseIdentity
  (Protected, _) -> Unprotect
  (Both, Migrate) -> FinishMigration
  (Both, _) -> RefuseBoth
  (Lost, Restore) -> RestoreLost
  (Lost, _) -> RefuseLost
