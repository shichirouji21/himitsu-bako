-- | Pure store decisions: which record a save overwrites, which duplicates
-- it retires, and whether a set of entry changes would alter an identity or
-- another recoverable record through a symbolic dependency.
module HimitsuBako.Plan
  ( EntryKey (..)
  , sameEntry
  , ParentRef (..)
  , Entry (..)
  , EntryState (..)
  , SaveTarget (..)
  , planSave
  , findByName
  , Change (..)
  , changedKey
  , Dependent (..)
  , dependencyConflicts
  , RenameDecision (..)
  , planRename
  ) where

import Data.Char (toLower)
import Data.List (nub)
import HimitsuBako.Name

-- | A directory entry: the identity of the directory holding it, its name
-- as spelled on disk (or as written, when no such entry exists), and
-- whether it exists. Compare keys with 'sameEntry', not '=='.
data EntryKey = EntryKey
  { keyParent :: ParentRef
  , keyName :: String
  , keyExists :: Bool
  }
  deriving stock (Eq, Show)

-- | Whether two keys can denote the same directory entry. Two existing
-- entries are the same only under the same on-disk spelling, so
-- case-distinct entries of a case-sensitive file system stay distinct
-- (and hard links, being separate entries, are never the same). A name
-- that does not exist could still come to denote an entry spelled with
-- different letter case, so it is matched case-insensitively; this only
-- ever blocks a change.
sameEntry :: EntryKey -> EntryKey -> Bool
sameEntry a b
  | keyParent a /= keyParent b = False
  | keyExists a && keyExists b = keyName a == keyName b
  | otherwise = map toLower (keyName a) == map toLower (keyName b)

-- | The containing directory by device and inode, or by its path text when
-- it does not exist (a dangling link).
data ParentRef
  = ParentId Integer Integer
  | ParentText FilePath
  deriving stock (Eq, Show)

data EntryState
  = Readable StoredName
  | Unreadable
  deriving stock (Eq, Show)

-- | One discovered ciphertext entry, in discovery (byte-sorted) order.
data Entry = Entry
  { entryPath :: FilePath
  , entryKey :: EntryKey
  , entryState :: EntryState
  }
  deriving stock (Eq, Show)

findByName :: SecretName -> [Entry] -> [Entry]
findByName name = filter matches
  where
    matches e = case entryState e of
      Readable stored -> sameName name stored
      Unreadable -> False

data SaveTarget
  = -- | Replace the first match, then retire the remaining matches.
    Overwrite Entry [Entry]
  | CreateNew
  deriving stock (Eq, Show)

planSave :: SecretName -> [Entry] -> SaveTarget
planSave name entries = case findByName name entries of
  (first : duplicates) -> Overwrite first duplicates
  [] -> CreateNew

data RenameDecision
  = AlreadyNamed
  | NameTaken
  | RenameTo SecretName
  deriving stock (Eq, Show)

-- | The baseline accepts a rename to the same name before scanning, and
-- refuses a new name that any readable record already carries.
planRename :: StoredName -> SecretName -> [Entry] -> RenameDecision
planRename current new entries
  | sameName new current = AlreadyNamed
  | not (null (findByName new entries)) = NameTaken
  | otherwise = RenameTo new

data Change
  = ReplaceEntry EntryKey
  | RemoveEntry EntryKey
  | CreateEntry EntryKey
  deriving stock (Eq, Show)

changedKey :: Change -> EntryKey
changedKey = \case
  ReplaceEntry k -> k
  RemoveEntry k -> k
  CreateEntry k -> k

-- | A protected entry (identity or a ciphertext record) and every entry
-- traversed while resolving it, starting with itself.
data Dependent = Dependent
  { dependentKey :: EntryKey
  , dependentChain :: [EntryKey]
  }
  deriving stock (Eq, Show)

-- | Protected entries whose resolution passes through a changed entry
-- other than themselves. Entries that are themselves changed by the plan
-- are intended changes and are not reported.
dependencyConflicts :: [Change] -> [Dependent] -> [EntryKey]
dependencyConflicts changes dependents =
  nub
    [ dependentKey d
    | d <- dependents
    , not (isChanged (dependentKey d))
    , any isChanged (drop 1 (dependentChain d))
    ]
  where
    isChanged k = any (sameEntry k . changedKey) changes
