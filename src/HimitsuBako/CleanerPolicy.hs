-- | Pure decisions for the delayed clipboard cleaner.
module HimitsuBako.CleanerPolicy
  ( ScheduleDecision (..)
  , planCleaner
  , ClipboardObservation (..)
  , ClearDecision (..)
  , decideClear
  , deadlineNanos
  , remainingMicros
  ) where

import Data.ByteString (ByteString)
import qualified Data.ByteString as B
import Numeric.Natural (Natural)

data ScheduleDecision tool
  = -- | Timeout zero or an empty value: nothing to schedule and no notice.
    NoCleaner
  | -- | Positive timeout and nonempty value, but no reader for the backend
    -- that wrote: warn that the clipboard will not be cleared.
    NoMatchingReader
  | ScheduleCleaner tool
  deriving stock (Eq, Show)

planCleaner :: Natural -> ByteString -> Maybe tool -> ScheduleDecision tool
planCleaner timeoutSeconds secret reader
  | timeoutSeconds == 0 = NoCleaner
  | B.null secret = NoCleaner
  | otherwise = maybe NoMatchingReader ScheduleCleaner reader

data ClipboardObservation
  = ObservedContents ByteString
  | ObservationFailed
  deriving stock (Eq, Show)

data ClearDecision = ClearClipboard | LeaveClipboard
  deriving stock (Eq, Show)

-- | Only an exact successful match permits clearing.
decideClear :: ByteString -> ClipboardObservation -> ClearDecision
decideClear expected = \case
  ObservedContents current | current == expected -> ClearClipboard
  _ -> LeaveClipboard

-- | Deadline in monotonic nanoseconds, computed without fixed-width
-- overflow.
deadlineNanos :: Integer -> Natural -> Integer
deadlineNanos now seconds = now + toInteger seconds * 1000000000

-- | Remaining time to sleep, in microseconds, clamped to one chunk so that
-- callers can sleep in bounded steps.
remainingMicros :: Integer -> Integer -> Int
remainingMicros deadline now =
  let micros = (deadline - now + 999) `div` 1000
      chunk = 3600 * 1000000
   in fromInteger (max 0 (min chunk micros))
