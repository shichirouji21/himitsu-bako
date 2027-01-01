-- | The bytes of identity.enclave: one line that names the format and its
-- version, the lengths of the two parts in two bytes each (the higher first),
-- the Enclave's key and the encrypted key line, and nothing after them.
module HimitsuBako.Core.ProtectedFile
  ( encodeProtected
  , decodeProtected
  , Unreadable (..)
  , protectedLimit
  ) where

import Data.Bits (shiftR)
import Data.ByteString (ByteString)
import qualified Data.ByteString as B (all, drop, elemIndex, isPrefixOf, length, null, pack, splitAt, take, unpack)
import qualified Data.ByteString.Char8 as BC (pack)

import HimitsuBako.Core.Enclave (Sealed (..))

data Unreadable
  = OtherVersion
  | Malformed
  deriving (Eq, Show)

-- | No file of this format is longer.
protectedLimit :: Int
protectedLimit = 16384

title :: ByteString
title = BC.pack "himitsu-bako protected identity "

encodeProtected :: Sealed -> ByteString
encodeProtected (Sealed k s) = title <> BC.pack "1\n" <> size k <> size s <> k <> s
  where
    size x = B.pack [fromIntegral (B.length x `shiftR` 8), fromIntegral (B.length x)]

decodeProtected :: ByteString -> Either Unreadable Sealed
decodeProtected file
  | not (title `B.isPrefixOf` file) || B.length file > protectedLimit = Left Malformed
  | otherwise = case B.elemIndex 10 rest of
      Just n
        | version == BC.pack "1" -> parts (B.drop (n + 1) rest)
        | n > 0 && n < 10 && B.all (\w -> w >= 48 && w <= 57) version -> Left OtherVersion
        where
          version = B.take n rest
      _ -> Left Malformed
  where
    rest = B.drop (B.length title) file
    parts body = case map fromIntegral (B.unpack (B.take 4 body)) of
      [a, b, c, d]
        | not (B.null k) && not (B.null s) && B.length both == n + m -> Right (Sealed k s)
        where
          (n, m) = (a * 256 + b, c * 256 + d) :: (Int, Int)
          both = B.drop 4 body
          (k, s) = B.splitAt n both
      _ -> Left Malformed
