-- | The decision whether a child may be started without the library's
-- close-every-descriptor loop (pure). Children inherit only what the spawn
-- installs on 0, 1 and 2 when every other descriptor is close-on-exec; any
-- doubt about that refuses the launch, never lets it leak.
module HimitsuBako.Isolation
  ( StandardSlots (..)
  , RangeMarking (..)
  , Enumeration (..)
  , MarkOutcome (..)
  , decideIsolation
  ) where

-- | Descriptors 0-2 must be open so that no later descriptor takes a
-- standard slot (a dup2(fd, fd) at spawn would keep its close-on-exec).
data StandardSlots = SlotsOpen | SlotsUnfillable String
  deriving stock (Eq, Show)

-- | Marking every descriptor from 3 upwards in one operation
-- (close_range with CLOSE_RANGE_CLOEXEC), independent of numbering,
-- limits or a descriptor listing.
data RangeMarking = RangeMarked | RangeUnavailable String
  deriving stock (Eq, Show)

-- | The fallback: list the open descriptors and mark each one.
data Enumeration = Listed [MarkOutcome] | ListingFailed String
  deriving stock (Eq, Show)

data MarkOutcome
  = Marked
  | -- | Closed between listing and marking (EBADF): nothing to inherit.
    Vanished
  | MarkFailed Int String
  deriving stock (Eq, Show)

-- | 'Right' only when closure is established: the range operation
-- succeeded, or every listed descriptor was marked or had vanished.
decideIsolation :: StandardSlots -> RangeMarking -> Maybe Enumeration -> Either String ()
decideIsolation slots range enumeration = case slots of
  SlotsUnfillable why -> Left ("standard descriptors unavailable: " ++ why)
  SlotsOpen -> case range of
    RangeMarked -> Right ()
    RangeUnavailable rangeWhy -> case enumeration of
      Nothing -> Left ("cannot mark inherited descriptors: " ++ rangeWhy)
      Just (ListingFailed why) -> Left ("cannot list inherited descriptors (" ++ rangeWhy ++ "; " ++ why ++ ")")
      Just (Listed outcomes) -> case [(fd, why) | MarkFailed fd why <- outcomes] of
        [] -> Right ()
        (fd, why) : _ -> Left ("cannot mark descriptor " ++ show fd ++ " close-on-exec: " ++ why)
