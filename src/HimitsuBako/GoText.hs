-- | Byte-oriented text helpers that reproduce the Go 1.1.0 baseline's
-- observable formatting and path rules. Everything here is pure.
module HimitsuBako.GoText
  ( goQuote
  , goTrimSpace
  , goCleanPosix
  , goCleanWindows
  , decodeRune
  ) where

import Data.Bits (shiftL, (.&.), (.|.))
import Data.ByteString (ByteString)
import qualified Data.ByteString as B
import Data.Char (GeneralCategory (..), chr, generalCategory, ord)
import Data.List (intercalate)
import Data.Word (Word8)
import Numeric (showHex)

-- | Decode one rune the way Go's @utf8.DecodeRune@ does: invalid,
-- overlong, surrogate or out-of-range encodings yield 'Nothing' with a
-- width of one byte. Returns 'Nothing' for the empty string as well.
decodeRune :: ByteString -> Maybe (Maybe Char, Int)
decodeRune bs = case B.uncons bs of
  Nothing -> Nothing
  Just (b0, rest)
    | b0 < 0x80 -> Just (Just (chr (fromIntegral b0)), 1)
    | b0 >= 0xC2 && b0 <= 0xDF -> multi 1 (fromIntegral b0 .&. 0x1F) 0x80 0xBF rest
    | b0 == 0xE0 -> multi 2 (fromIntegral b0 .&. 0x0F) 0xA0 0xBF rest
    | b0 == 0xED -> multi 2 (fromIntegral b0 .&. 0x0F) 0x80 0x9F rest
    | b0 >= 0xE1 && b0 <= 0xEF -> multi 2 (fromIntegral b0 .&. 0x0F) 0x80 0xBF rest
    | b0 == 0xF0 -> multi 3 (fromIntegral b0 .&. 0x07) 0x90 0xBF rest
    | b0 >= 0xF1 && b0 <= 0xF3 -> multi 3 (fromIntegral b0 .&. 0x07) 0x80 0xBF rest
    | b0 == 0xF4 -> multi 3 (fromIntegral b0 .&. 0x07) 0x80 0x8F rest
    | otherwise -> Just (Nothing, 1)
  where
    multi :: Int -> Int -> Word8 -> Word8 -> ByteString -> Maybe (Maybe Char, Int)
    multi count lead firstLo firstHi rest =
      case continuation count firstLo firstHi rest lead of
        Just value -> Just (Just (chr value), count + 1)
        Nothing -> Just (Nothing, 1)
    continuation :: Int -> Word8 -> Word8 -> ByteString -> Int -> Maybe Int
    continuation 0 _ _ _ acc = Just acc
    continuation n lo hi rest acc = case B.uncons rest of
      Just (b, rest')
        | b >= lo && b <= hi ->
            continuation (n - 1) 0x80 0xBF rest' ((acc `shiftL` 6) .|. (fromIntegral b .&. 0x3F))
      _ -> Nothing

-- | Go's @strconv.Quote@ applied to a byte string, as used by @%q@.
goQuote :: ByteString -> String
goQuote input = '"' : go input
  where
    go bs = case decodeRune bs of
      Nothing -> "\""
      Just (Nothing, width) -> hexByte (B.head bs) ++ go (B.drop width bs)
      Just (Just c, width) -> escapeRune c ++ go (B.drop width bs)
    hexByte b = "\\x" ++ pad 2 (showHex b "")
    escapeRune c
      | c == '"' || c == '\\' = ['\\', c]
      | goIsPrint c = [c]
      | otherwise = case c of
          '\a' -> "\\a"
          '\b' -> "\\b"
          '\f' -> "\\f"
          '\n' -> "\\n"
          '\r' -> "\\r"
          '\t' -> "\\t"
          '\v' -> "\\v"
          _
            | ord c < 0x20 || ord c == 0x7F -> "\\x" ++ pad 2 (showHex (ord c) "")
            | ord c < 0x10000 -> "\\u" ++ pad 4 (showHex (ord c) "")
            | otherwise -> "\\U" ++ pad 8 (showHex (ord c) "")
    pad n s = replicate (n - length s) '0' ++ s

-- | Go's @unicode.IsPrint@: letters, marks, numbers, punctuation, symbols
-- and the ASCII space only.
goIsPrint :: Char -> Bool
goIsPrint ' ' = True
goIsPrint c = generalCategory c `elem` printable
  where
    printable =
      [ UppercaseLetter, LowercaseLetter, TitlecaseLetter, ModifierLetter, OtherLetter
      , NonSpacingMark, SpacingCombiningMark, EnclosingMark
      , DecimalNumber, LetterNumber, OtherNumber
      , ConnectorPunctuation, DashPunctuation, OpenPunctuation, ClosePunctuation
      , InitialQuote, FinalQuote, OtherPunctuation
      , MathSymbol, CurrencySymbol, ModifierSymbol, OtherSymbol
      ]

-- | Go's @strings.TrimSpace@ over UTF-8 bytes (Unicode White_Space).
goTrimSpace :: ByteString -> ByteString
goTrimSpace = dropTrailing . dropLeading
  where
    dropLeading bs = case decodeRune bs of
      Just (Just c, w) | isGoSpace c -> dropLeading (B.drop w bs)
      _ -> bs
    dropTrailing bs
      | B.null bs = bs
      | otherwise = case lastRune bs of
          Just (c, w) | isGoSpace c -> dropTrailing (B.take (B.length bs - w) bs)
          _ -> bs
    lastRune bs =
      let candidates = [w | w <- [1 .. min 4 (B.length bs)]]
          tryWidth w = case decodeRune (B.drop (B.length bs - w) bs) of
            Just (Just c, w') | w' == w -> Just (c, w)
            _ -> Nothing
       in firstJust (map tryWidth candidates)
    firstJust = foldr (\x acc -> maybe acc Just x) Nothing

isGoSpace :: Char -> Bool
isGoSpace c =
  c `elem` ("\t\n\v\f\r \x85\xA0\x1680\x2028\x2029\x202F\x205F\x3000" :: String)
    || (c >= '\x2000' && c <= '\x200A')

-- | Go's @path/filepath.Clean@ for Unix-like systems.
goCleanPosix :: FilePath -> FilePath
goCleanPosix "" = "."
goCleanPosix path =
  let rooted = take 1 path == "/"
      parts = foldl step [] (splitOn '/' path)
      step acc part = case part of
        "" -> acc
        "." -> acc
        ".." -> case acc of
          (x : xs) | x /= ".." -> xs
          _ | rooted -> acc
            | otherwise -> ".." : acc
        _ -> part : acc
      body = intercalate "/" (reverse parts)
      result = (if rooted then "/" else "") ++ body
   in if null result then "." else result

-- | Go's @path/filepath.Clean@ for Windows: slashes become backslashes and
-- a drive or UNC volume prefix is preserved.
goCleanWindows :: FilePath -> FilePath
goCleanWindows path0 =
  let path = map (\c -> if c == '/' then '\\' else c) path0
      (volume, rest) = splitVolume path
      rooted = take 1 rest == "\\"
      parts = foldl step [] (splitOn '\\' rest)
      step acc part = case part of
        "" -> acc
        "." -> acc
        ".." -> case acc of
          (x : xs) | x /= ".." -> xs
          _ | rooted -> acc
            | otherwise -> ".." : acc
        _ -> part : acc
      body = intercalate "\\" (reverse parts)
      cleaned = (if rooted then "\\" else "") ++ body
   in volume ++ (if null cleaned && null volume then "." else cleaned)
  where
    splitVolume p = case p of
      (d : ':' : r) | d `elem` (['a' .. 'z'] ++ ['A' .. 'Z']) -> ([d, ':'], r)
      ('\\' : '\\' : r) ->
        let (host, r1) = break (== '\\') r
            (share, r2) = break (== '\\') (drop 1 r1)
         in if null host || null share then ("", p) else ("\\\\" ++ host ++ "\\" ++ share, r2)
      _ -> ("", p)

splitOn :: Char -> String -> [String]
splitOn sep s = case break (== sep) s of
  (chunk, []) -> [chunk]
  (chunk, _ : rest) -> chunk : splitOn sep rest
