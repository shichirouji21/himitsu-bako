-- This module is derived from internal/bech32/bech32.go of age, at commit
-- b8564adb6d58329b8a3e267360ca2b0abc4efe1d of https://github.com/FiloSottile/age
-- (age 1.3.1), which carries this notice:
--
-- Copyright (c) 2017 Takatoshi Nakagawa
-- Copyright (c) 2019 The age Authors
--
-- Permission is hereby granted, free of charge, to any person obtaining a copy
-- of this software and associated documentation files (the "Software"), to deal
-- in the Software without restriction, including without limitation the rights
-- to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
-- copies of the Software, and to permit persons to whom the Software is
-- furnished to do so, subject to the following conditions:
--
-- The above copyright notice and this permission notice shall be included in
-- all copies or substantial portions of the Software.
--
-- THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
-- IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
-- FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
-- AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
-- LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
-- OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN
-- THE SOFTWARE.

-- | Bech32 decoding (BIP 173), as age's own bech32 package uses it for keys.
-- An encoding, not cryptography: it lets the port check an identity line
-- before any age process sees it (A2).
module HimitsuBako.Core.Bech32
  ( decode
  ) where

import Data.Bits (shiftL, shiftR, xor, (.&.), (.|.))
import Data.ByteString (ByteString)
import qualified Data.ByteString as B (all, drop, elemIndexEnd, length, map, null, pack, take, unpack)
import Data.Char (chr, ord, toLower, toUpper)
import qualified Data.ByteString.Char8 as BC (pack)
import Data.List (elemIndex)
import Data.Word (Word8)

import HimitsuBako.Core.Quote (decodeRune)

charset :: String
charset = "qpzry9x8gf2tvdw0s3jn54khce6mua7l"

-- | (human-readable part as written, data bytes) or the reason, in the
-- order and words of age's bech32.Decode.
decode :: ByteString -> Either ByteString (ByteString, ByteString)
decode s
  | lowerS /= s && upperS /= s = Left (BC.pack "mixed case")
  | pos < 1 || pos + 7 > B.length s =
      Left (BC.pack ("separator '1' at invalid position: pos=" ++ show pos ++ ", len=" ++ show (B.length s)))
  | otherwise = do
      mapM_ hrpChar (runes hrp)
      vals <- traverse value (runes (B.drop (pos + 1) lowerS))
      if not (verify (B.unpack (B.take pos lowerS)) vals)
        then Left (BC.pack "invalid checksum")
        else case convertBits (take (length vals - 6) vals) of
          Nothing -> Left (BC.pack "illegal zero padding")
          Just bytes -> Right (hrp, B.pack bytes)
  where
    lowerS = goCase toLower s
    upperS = goCase toUpper s
    pos = maybe (-1) id (B.elemIndexEnd 49 s)  -- the last '1'
    hrp = B.take pos s
    hrpChar (i, c)
      | c < 33 || c > 126 = Left (BC.pack ("invalid character human-readable part: s[" ++ show i ++ "]=" ++ show c))
      | otherwise = Right ()
    value (i, c) = case elemIndex (chr c) charset of
      Just d -> Right (fromIntegral d :: Word8)
      Nothing -> Left (BC.pack ("invalid character data part: s[" ++ show i ++ "]=" ++ show c))

-- | Go's `for p, c := range s`: each rune with its byte offset; a byte that
-- does not begin a valid rune is U+FFFD (65533), one byte wide.
runes :: ByteString -> [(Int, Int)]
runes = go 0
  where
    go off b
      | B.null b = []
      | otherwise = case decodeRune b of
          Just (c, n) -> (off, ord c) : go (off + n) (B.drop n b)
          Nothing -> (off, 0xFFFD) : go (off + 1) (B.drop 1 b)

polymod :: [Word8] -> Int
polymod = foldl step 1
  where
    gens = [0x3b6a57b2, 0x26508e6d, 0x1ea119fa, 0x3d4233dd, 0x2a1462b3]
    step chk v =
      let b = chk `shiftR` 25
          chk' = ((chk .&. 0x1ffffff) `shiftL` 5) `xor` fromIntegral v
       in foldl (\c (i, g) -> if (b `shiftR` i) .&. 1 == 1 then c `xor` g else c) chk' (zip [0 ..] gens)

verify :: [Word8] -> [Word8] -> Bool
verify hrp vals = polymod (expand hrp ++ vals) == 1
  where
    expand h = map (`shiftR` 5) h ++ [0] ++ map (.&. 31) h

-- | 5-bit groups to bytes, without padding.
convertBits :: [Word8] -> Maybe [Word8]
convertBits = go 0 0 []
  where
    go :: Int -> Int -> [Word8] -> [Word8] -> Maybe [Word8]
    go acc bits out [] =
      if bits >= 5 || ((acc `shiftL` (8 - bits)) .&. 0xff) /= 0 then Nothing else Just (reverse out)
    go acc bits out (v : vs) =
      let acc' = (acc `shiftL` 5) .|. fromIntegral v
          bits' = bits + 5
       in if bits' >= 8
            then go (acc' .&. ((1 `shiftL` (bits' - 8)) - 1)) (bits' - 8) (fromIntegral (acc' `shiftR` (bits' - 8)) : out) vs
            else go acc' bits' out vs

-- | Go's strings.ToLower / ToUpper over bytes (age compares s with both):
-- every rune mapped by Unicode's simple case mapping; a byte that does not
-- begin a valid rune becomes U+FFFD, so a key line holding one is "mixed
-- case", as age 1.3.1 itself decides (C11).
goCase :: (Char -> Char) -> ByteString -> ByteString
goCase f s
  | B.all (< 0x80) s = B.map (\w -> fromIntegral (ord (f (chr (fromIntegral w))))) s
  | otherwise = B.pack (go s)
  where
    go b
      | B.null b = []
      | otherwise = case decodeRune b of
          Just (c, n) -> utf8 (f c) ++ go (B.drop n b)
          Nothing -> [0xEF, 0xBF, 0xBD] ++ go (B.drop 1 b)

-- | The UTF-8 encoding of one character.
utf8 :: Char -> [Word8]
utf8 c
  | n < 0x80 = [fromIntegral n]
  | n < 0x800 = [0xC0 .|. hi 6, cont 0]
  | n < 0x10000 = [0xE0 .|. hi 12, cont 6, cont 0]
  | otherwise = [0xF0 .|. hi 18, cont 12, cont 6, cont 0]
  where
    n = ord c
    hi k = fromIntegral (n `shiftR` k)
    cont k = 0x80 .|. (fromIntegral (n `shiftR` k) .&. 0x3F)
