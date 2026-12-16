-- | Bytes as the String the process library encodes back to the same bytes.
--
-- GHC encodes command arguments and environment entries with the file system
-- encoding in its round-trip mode, whatever the locale: a character below
-- 0x80 is that byte, and U+DC80..U+DCFF stands for the byte 0x80..0xFF. So a
-- byte string mapped this way reaches the child unchanged (INV-06).
module HimitsuBako.Core.FsString
  ( toFsString
  , fromFsString
  ) where

import Data.Bits (shiftR, (.&.), (.|.))
import Data.ByteString (ByteString)
import qualified Data.ByteString as B (pack, unpack)
import Data.Char (chr, ord)

toFsString :: ByteString -> String
toFsString = map (\w -> if w < 0x80 then chr (fromIntegral w) else chr (0xDC00 + fromIntegral w)) . B.unpack

-- | The inverse for strings that came from the system (program name): a
-- round-trip escape is its byte, any other character its UTF-8 bytes.
fromFsString :: String -> ByteString
fromFsString = B.pack . concatMap enc
  where
    enc c
      | o >= 0xDC80 && o <= 0xDCFF = [fromIntegral (o - 0xDC00)]
      | o < 0x80 = [fromIntegral o]
      | o < 0x800 = [0xC0 .|. fromIntegral (o `shiftR` 6), 0x80 .|. fromIntegral (o .&. 0x3F)]
      | o < 0x10000 =
          [0xE0 .|. fromIntegral (o `shiftR` 12), 0x80 .|. fromIntegral ((o `shiftR` 6) .&. 0x3F), 0x80 .|. fromIntegral (o .&. 0x3F)]
      | otherwise =
          [ 0xF0 .|. fromIntegral (o `shiftR` 18), 0x80 .|. fromIntegral ((o `shiftR` 12) .&. 0x3F)
          , 0x80 .|. fromIntegral ((o `shiftR` 6) .&. 0x3F), 0x80 .|. fromIntegral (o .&. 0x3F)
          ]
      where
        o = ord c
