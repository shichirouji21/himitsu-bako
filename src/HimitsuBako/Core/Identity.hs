-- | The store identity (C11, A2): the first non-empty, non-# line of
-- identity.txt, trimmed, must be an X25519 secret key. Only that line ever
-- reaches age.
module HimitsuBako.Core.Identity
  ( KeyLine
  , keyLineBytes
  , IdentityProblem (..)
  , readIdentity
  , firstKeyLine
  , furtherLine
  , furtherKey
  , trimSpace
  , Presence (..)
  , IdentityAction (..)
  , identityAction
  ) where

import Data.ByteString (ByteString)
import qualified Data.ByteString as B (drop, isInfixOf, isPrefixOf, isSuffixOf, length, map, pack, split, take, uncons)
import qualified Data.ByteString.Char8 as BC (pack)

import qualified HimitsuBako.Core.Bech32 as Bech32

-- | A validated X25519 key line; no Show instance.
newtype KeyLine = KeyLine ByteString

keyLineBytes :: KeyLine -> ByteString
keyLineBytes (KeyLine k) = k

data IdentityProblem
  = NoIdentity  -- ^ no key line at all
  | InvalidIdentity ByteString  -- ^ the cause
  deriving (Eq, Show)

-- | Go's strings.TrimSpace: leading and trailing white space as Unicode
-- defines it (unicode.IsSpace), read as UTF-8 runes. A byte that does not
-- begin a valid rune is not white space, so a lone 0x85 or 0xA0 stays.
trimSpace :: ByteString -> ByteString
trimSpace = dropEnd . dropStart
  where
    dropStart b = case [n | n <- spaceRunes, n `B.isPrefixOf` b] of
      (n : _) -> dropStart (B.drop (B.length n) b)
      [] -> b
    dropEnd b = case [n | n <- spaceRunes, n `B.isSuffixOf` b] of
      (n : _) -> dropEnd (B.take (B.length b - B.length n) b)
      [] -> b

-- | The UTF-8 encodings of Go's white space: \t \n \v \f \r, space, U+0085,
-- U+00A0, U+1680, U+2000-U+200A, U+2028, U+2029, U+202F, U+205F, U+3000.
spaceRunes :: [ByteString]
spaceRunes =
  map B.pack $
    [[w] | w <- [9, 10, 11, 12, 13, 32]]
      ++ [[0xC2, 0x85], [0xC2, 0xA0], [0xE1, 0x9A, 0x80]]
      ++ [[0xE2, 0x80, w] | w <- [0x80 .. 0x8A] ++ [0xA8, 0xA9, 0xAF]]
      ++ [[0xE2, 0x81, 0x9F], [0xE3, 0x80, 0x80]]

firstKeyLine :: ByteString -> Maybe ByteString
firstKeyLine content = case contentLines content of
  [] -> Nothing
  (l : _) -> Just l

-- | Whether another line follows the first that counts. Such a line is ignored
-- (C11), and removing the file would lose it.
furtherLine :: ByteString -> Bool
furtherLine = not . null . drop 1 . contentLines

-- | Whether a further line, a comment included, holds a key of any kind that
-- age knows. Somebody may need it for other files.
furtherKey :: ByteString -> Bool
furtherKey content = length (filter (holdsKey . B.map upper) (B.split 10 content)) > 1
  where
    holdsKey l = any ((`B.isInfixOf` l) . BC.pack) ["AGE-SECRET-KEY-1", "AGE-SECRET-KEY-PQ-1", "AGE-PLUGIN-"]
    upper w = if w >= 97 && w <= 122 then w - 32 else w

-- | The trimmed lines that are neither empty nor comments.
contentLines :: ByteString -> [ByteString]
contentLines content = [t | l <- B.split 10 content, let t = trimSpace l, Just (c, _) <- [B.uncons t], c /= 35]  -- '#'

readIdentity :: ByteString -> Either IdentityProblem KeyLine
readIdentity content = case firstKeyLine content of
  Nothing -> Left NoIdentity
  Just line -> case Bech32.decode line of
    Left e -> Left (InvalidIdentity (BC.pack "malformed secret key: " <> e))
    Right (hrp, dat)
      | hrp /= BC.pack "AGE-SECRET-KEY-" ->
          Left (InvalidIdentity (BC.pack "malformed secret key: unknown type " <> quoted hrp))
      | B.length dat /= 32 ->
          Left (InvalidIdentity (BC.pack "malformed secret key: invalid X25519 secret key"))
      | otherwise -> Right (KeyLine line)
  where
    quoted h = BC.pack "\"" <> h <> BC.pack "\""

-- | What a save finds at identity.txt.
data Presence = IdPresent | IdAbsent | IdDangling
  deriving (Eq, Show)

-- | What a save does about its identity (W2, D4, D6).
data IdentityAction
  = UseExisting
  | CreateNew
  | RefuseMissing  -- ^ D4: missing (a dangling link counts) while secrets exist
  | RefuseDangling  -- ^ D6: a dangling link in a store without secrets
  deriving (Eq, Show)

-- | The first look at identity.txt, whether secrets/ has *.age entries (asked
-- only when the first look did not find it), and the second look taken after
-- that listing (so that a concurrent first save is no lost identity).
identityAction :: Presence -> Bool -> Presence -> IdentityAction
identityAction IdPresent _ _ = UseExisting
identityAction _ True IdPresent = UseExisting
identityAction _ True _ = RefuseMissing
identityAction IdDangling False _ = RefuseDangling
identityAction IdAbsent False _ = CreateNew
