-- | QuickCheck generators for byte-oriented inputs.
module Test.Fixtures
  ( Bytes (..)
  , Stored (..)
  ) where

import qualified Data.ByteString as B
import HimitsuBako.Name
import Test.QuickCheck

-- | Arbitrary bytes, biased toward the delimiters that matter here.
newtype Bytes = Bytes B.ByteString
  deriving stock (Show)

instance Arbitrary Bytes where
  arbitrary = Bytes . B.pack <$> listOf byte
    where
      byte = frequency [(6, arbitrary), (1, elements [9, 10, 13, 0, 32, 0xff, 0xc3, 0x5c])]
  shrink (Bytes b) = map (Bytes . B.pack) (shrink (B.unpack b))

-- | A legacy-compatible stored name: nonempty, no LF, possibly with tab,
-- CR, NUL or invalid UTF-8.
newtype Stored = Stored {unStored :: StoredName}
  deriving stock (Show)

instance Arbitrary Stored where
  arbitrary = do
    Bytes raw <- arbitrary
    let cleaned = B.filter (/= 10) raw
        nonEmpty = if B.null cleaned then "n" else cleaned
    maybe (error "generator") (pure . Stored) (storedName nonEmpty)
