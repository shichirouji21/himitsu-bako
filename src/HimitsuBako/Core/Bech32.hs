-- | Bech32 decoding (BIP 173), as age's own bech32 package uses it for keys.
-- An encoding, not cryptography: it lets the port check an identity line
-- before any age process sees it (A2).
module HimitsuBako.Core.Bech32
  ( decode
  ) where

import Data.Bits (shiftL, shiftR, xor, (.&.), (.|.))
import Data.ByteString (ByteString)
import qualified Data.ByteString as B (drop, elemIndexEnd, length, map, pack, take, unpack)
import qualified Data.ByteString.Char8 as BC (pack)
import Data.List (elemIndex)
import Data.Word (Word8)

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
      mapM_ hrpChar (zip [0 :: Int ..] (B.unpack hrp))
      vals <- traverse value (zip [0 :: Int ..] (B.unpack (B.drop (pos + 1) lowerS)))
      if not (verify (B.unpack (B.take pos lowerS)) vals)
        then Left (BC.pack "invalid checksum")
        else case convertBits (take (length vals - 6) vals) of
          Nothing -> Left (BC.pack "illegal zero padding")
          Just bytes -> Right (hrp, B.pack bytes)
  where
    lowerS = B.map (\c -> if c >= 65 && c <= 90 then c + 32 else c) s
    upperS = B.map (\c -> if c >= 97 && c <= 122 then c - 32 else c) s
    pos = maybe (-1) id (B.elemIndexEnd 49 s)  -- the last '1'
    hrp = B.take pos s
    hrpChar (i, c)
      | c < 33 || c > 126 = Left (BC.pack ("invalid character human-readable part: s[" ++ show i ++ "]=" ++ show c))
      | otherwise = Right ()
    value (i, c) = case elemIndex (toEnum (fromIntegral c)) charset of
      Just d -> Right (fromIntegral d :: Word8)
      Nothing -> Left (BC.pack ("invalid character data part: s[" ++ show i ++ "]=" ++ show c))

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
