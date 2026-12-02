-- | Pure store decisions: which record a save overwrites, which duplicates
-- it retires, and whether a set of entry changes would alter an identity or
-- another recoverable record through a symbolic dependency.
module HimitsuBako.Plan
  ( EntryKey (..)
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

import Data.List (nub)
import HimitsuBako.Name

-- | A directory entry: the identity of the directory holding it and its
-- case-folded name. Keys are only used to block a change, so folding can
-- only make the check stricter on case-sensitive file systems.
data EntryKey = EntryKey ParentRef String
  deriving stock (Eq, Show)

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
    , dependentKey d `notElem` changed
    , any (`elem` changed) (drop 1 (dependentChain d))
    ]
  where
    changed = map changedKey changes
