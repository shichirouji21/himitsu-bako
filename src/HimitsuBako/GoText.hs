-- | Byte-oriented text helpers that reproduce the Go 1.1.0 baseline's
-- observable formatting and path rules. Everything here is pure.
module HimitsuBako.GoText
  ( goQuote
  , goTrimSpace
  , goCleanPosix
  , goCleanWindows
  , goJoinWindows
  , goVolumeNameLenWindows
  , decodeRune
  ) where

import Data.Bits (shiftL, (.&.), (.|.))
import Data.ByteString (ByteString)
import qualified Data.ByteString as B
import Data.Char (GeneralCategory (..), chr, generalCategory, ord)
import Data.Foldable (toList)
import Data.List (intercalate, isPrefixOf)
import qualified Data.Sequence as Seq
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

-- Windows paths follow Go 1.26 (the toolchain that built the pinned
-- 1.1.0 baseline): internal/filepathlite volumeNameLen, Clean with
-- postClean, and path/filepath.Join.
--
-- goVolumeNameLenWindows, goCleanWindows and goJoinWindows are ported
-- from Go 1.26.2:
--   src/internal/filepathlite/path.go          Copyright 2024 The Go Authors.
--   src/internal/filepathlite/path_windows.go  Copyright 2010 The Go Authors.
--   src/path/filepath/path_windows.go          Copyright 2024 The Go Authors.
-- All rights reserved. Use of that source code is governed by a BSD-style
-- license (Copyright 2009 The Go Authors) that can be found in the file
-- LICENSE-GO, which applies to these ported portions.

isWinSep :: Char -> Bool
isWinSep c = c == '\\' || c == '/'

-- | Length of the leading volume name: a drive (any ASCII character
-- followed by a colon), a UNC host and share, or a local-device or NT
-- object path prefix.
goVolumeNameLenWindows :: FilePath -> Int
goVolumeNameLenWindows p = case p of
  (d : ':' : _) | d < '\x80' -> 2
  (c : _) | isWinSep c -> device
  _ -> 0
  where
    n = length p
    device
      | prefixFold "\\\\.\\UNC" = uncLen 8
      | prefixFold "\\\\." || prefixFold "\\\\?" || prefixFold "\\??" =
          if n == 3
            then 3
            else case break isWinSep (drop 4 p) of
              (_, _ : rest) -> n - length rest - 1
              (_, []) -> n
      | n >= 2 && isWinSep (p !! 1) = uncLen 2
      | otherwise = 0
    prefixFold pre =
      n >= length pre
        && and (zipWith (\x y -> if isWinSep x then isWinSep y else asciiUpper x == asciiUpper y) pre p)
        && (n == length pre || isWinSep (p !! length pre))
    asciiUpper c = if c >= 'a' && c <= 'z' then toEnum (fromEnum c - 32) else c
    -- The index of the second separator at or after the prefix.
    uncLen prefixLen = go (0 :: Int) prefixLen (drop prefixLen p)
      where
        go _ _ [] = n
        go count i (c : cs)
          | isWinSep c = if count + 1 == 2 then i else go (count + 1) (i + 1) cs
          | otherwise = go count (i + 1) cs

-- | Go's @path/filepath.Clean@ for Windows, a literal port of Go 1.26's
-- loop and its lazy buffer. A bare drive becomes @C:.@; when the output
-- departed from the input (the buffer was allocated) and has no volume,
-- a first element containing a colon gets a @.\\@ prefix and a leading
-- @\\??@ gets @\\.@ (postClean, which scans the whole buffer as Go does).
goCleanWindows :: FilePath -> FilePath
goCleanWindows original
  | null path =
      if volLen > 1 && all isWinSep (take 2 original)
        then fromSlash original
        else original ++ "."
  | otherwise = fromSlash (render (postClean (finish (loop start0 r0 d0))))
  where
    volLen = goVolumeNameLenWindows original
    (volume, path) = splitAt volLen original
    pathS = Seq.fromList path
    n = Seq.length pathS
    at i = Seq.index pathS i
    rooted = isWinSep (at 0)
    -- The lazy buffer: Nothing while every byte written equals the input.
    append c (Nothing, w)
      | w < n && at w == c = (Nothing, w + 1)
      | otherwise = append c (Just (Seq.take w pathS <> Seq.replicate (n - w) '\0'), w)
    append c (Just b, w) = (Just (if w < Seq.length b then Seq.update w c b else b Seq.|> c), w + 1)
    index (Nothing, _) i = at i
    index (Just b, _) i = Seq.index b i
    (start0, r0, d0) = if rooted then (append '\\' (Nothing, 0), 1, 1) else ((Nothing, 0), 0, 0)
    loop out r dotdot
      | r >= n = out
      | isWinSep (at r) = loop out (r + 1) dotdot
      | at r == '.' && (r + 1 == n || isWinSep (at (r + 1))) = loop out (r + 1) dotdot
      | at r == '.' && r + 1 < n && at (r + 1) == '.' && (r + 2 == n || isWinSep (at (r + 2))) =
          let (b, w) = out
           in if w > dotdot
                then loop (backtrack (b, w - 1) dotdot) (r + 2) dotdot
                else
                  if not rooted
                    then
                      let out' = append '.' (append '.' (if w > 0 then append '\\' out else out))
                       in loop out' (r + 2) (snd out')
                    else loop out (r + 2) dotdot
      | otherwise =
          let (_, w) = out
              out1 = if (rooted && w /= 1) || (not rooted && w /= 0) then append '\\' out else out
              (element, r') = span' r
           in loop (foldl (flip append) out1 element) r' dotdot
    span' r = let e = takeWhile (not . isWinSep) (drop r path) in (e, r + length e)
    backtrack out@(b, w) dotdot
      | w > dotdot && not (isWinSep (index out w)) = backtrack (b, w - 1) dotdot
      | otherwise = out
    finish out@(_, w) = if w == 0 then append '.' out else out
    postClean out@(buf, w) = case buf of
      Just b | volLen == 0 ->
        if ':' `elem` takeWhile (not . isWinSep) (toList b)
          then (Just (Seq.fromList ".\\" <> b), w + 2)
          else
            if Seq.length b >= 3 && isWinSep (Seq.index b 0) && Seq.index b 1 == '?' && Seq.index b 2 == '?'
              then (Just (Seq.fromList "\\." <> b), w + 2)
              else out
      _ -> out
    render (buf, w) = case buf of
      Nothing -> take (volLen + w) original
      Just b -> volume ++ toList (Seq.take w b)
    fromSlash = map (\c -> if c == '/' then '\\' else c)

-- | Go's @path/filepath.Join@ for Windows: after an element ending in a
-- colon no separator is added (@Join("C:", "f") == "C:f"@, relative to
-- that drive's current directory); after a separator, leading separators
-- of the next element are dropped.
goJoinWindows :: [FilePath] -> FilePath
goJoinWindows elems = let s = foldl add "" elems in if null s then "" else goCleanWindows s
  where
    add acc e
      | null acc = e
      | isWinSep (last acc) =
          let e' = dropWhile isWinSep e
              device = length acc == 1 && "??" `isPrefixOf` e' && (length e' == 2 || isWinSep (e' !! 2))
           in acc ++ (if device then ".\\" else "") ++ e'
      | last acc == ':' = acc ++ e
      | otherwise = acc ++ "\\" ++ e

splitOn :: Char -> String -> [String]
splitOn sep s = case break (== sep) s of
  (chunk, []) -> [chunk]
  (chunk, _ : rest) -> chunk : splitOn sep rest
