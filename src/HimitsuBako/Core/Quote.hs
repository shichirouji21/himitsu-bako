-- | Go's @%q@ (strconv.Quote) of a byte string (C3).
--
-- Letters, marks, numbers, punctuation, symbols and the ASCII space stay as
-- they are; the double quote and the backslash are escaped; everything else,
-- other spaces and invalid UTF-8 included, uses Go's escapes. Categories come
-- from GHC's Unicode tables, which may differ from Go's for new code points
-- (D8).
module HimitsuBako.Core.Quote
  ( goQuote
  , decodeRune
  ) where

import Data.Bits (shiftL, (.&.), (.|.))
import Data.ByteString (ByteString)
import qualified Data.ByteString as B (drop, index, length, pack, take, uncons)
import qualified Data.ByteString.Char8 as BC (pack)
import Data.Char (GeneralCategory (..), chr, generalCategory, ord)
import Data.Word (Word8)
import Numeric (showHex)

goQuote :: ByteString -> ByteString
goQuote s = BC.pack "\"" <> mconcat (go s) <> BC.pack "\""
  where
    go b = case B.uncons b of
      Nothing -> []
      Just (w, _) -> case decodeRune b of
        Just (c, n) | w >= 0x80 -> escapeRune c (B.take n b) : go (B.drop n b)
        _
          | w < 0x80 -> escapeAscii w : go (B.drop 1 b)
          | otherwise -> hexByte w : go (B.drop 1 b)

escapeAscii :: Word8 -> ByteString
escapeAscii w
  | w == 34 = BC.pack "\\\""
  | w == 92 = BC.pack "\\\\"
  | w >= 0x20 && w < 0x7f = B.pack [w]
  | otherwise = case w of
      7 -> BC.pack "\\a"
      8 -> BC.pack "\\b"
      12 -> BC.pack "\\f"
      10 -> BC.pack "\\n"
      13 -> BC.pack "\\r"
      9 -> BC.pack "\\t"
      11 -> BC.pack "\\v"
      _ -> hexByte w

hexByte :: Word8 -> ByteString
hexByte w = BC.pack ("\\x" ++ pad 2 (showHex w ""))

escapeRune :: Char -> ByteString -> ByteString
escapeRune c raw
  | printable c = raw
  | ord c < 0x10000 = BC.pack ("\\u" ++ pad 4 (showHex (ord c) ""))
  | otherwise = BC.pack ("\\U" ++ pad 8 (showHex (ord c) ""))

pad :: Int -> String -> String
pad n s = replicate (n - length s) '0' ++ s

-- | Go's unicode.IsPrint for code points above ASCII: categories L, M, N, P, S.
printable :: Char -> Bool
printable c = case generalCategory c of
  UppercaseLetter -> True
  LowercaseLetter -> True
  TitlecaseLetter -> True
  ModifierLetter -> True
  OtherLetter -> True
  NonSpacingMark -> True
  SpacingCombiningMark -> True
  EnclosingMark -> True
  DecimalNumber -> True
  LetterNumber -> True
  OtherNumber -> True
  ConnectorPunctuation -> True
  DashPunctuation -> True
  OpenPunctuation -> True
  ClosePunctuation -> True
  InitialQuote -> True
  FinalQuote -> True
  OtherPunctuation -> True
  MathSymbol -> True
  CurrencySymbol -> True
  ModifierSymbol -> True
  OtherSymbol -> True
  _ -> False

-- | One UTF-8 encoded rune at the start, as Go's utf8.DecodeRune accepts it:
-- shortest form only, no surrogates, at most U+10FFFF. Nothing for an invalid
-- or truncated sequence.
decodeRune :: ByteString -> Maybe (Char, Int)
decodeRune b
  | B.length b == 0 = Nothing
  | b0 < 0x80 = Just (chr (fromIntegral b0), 1)
  | b0 < 0xC2 = Nothing
  | b0 < 0xE0 = two
  | b0 < 0xF0 = three
  | b0 < 0xF5 = four
  | otherwise = Nothing
  where
    b0 = B.index b 0
    cont i = B.length b > i && (B.index b i .&. 0xC0) == 0x80
    bits i = fromIntegral (B.index b i .&. 0x3F) :: Int
    two
      | cont 1 = Just (chr ((fromIntegral (b0 .&. 0x1F) `shiftL` 6) .|. bits 1), 2)
      | otherwise = Nothing
    three
      | cont 1 && cont 2 =
          let v = (fromIntegral (b0 .&. 0x0F) `shiftL` 12) .|. (bits 1 `shiftL` 6) .|. bits 2
           in if v < 0x800 || (v >= 0xD800 && v <= 0xDFFF) then Nothing else Just (chr v, 3)
      | otherwise = Nothing
    four
      | cont 1 && cont 2 && cont 3 =
          let v = (fromIntegral (b0 .&. 0x07) `shiftL` 18) .|. (bits 1 `shiftL` 12) .|. (bits 2 `shiftL` 6) .|. bits 3
           in if v < 0x10000 || v > 0x10FFFF then Nothing else Just (chr v, 4)
      | otherwise = Nothing
