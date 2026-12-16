-- | The store identity (C11, A2): the first non-empty, non-# line of
-- identity.txt, trimmed, must be an X25519 secret key. Only that line ever
-- reaches age.
module HimitsuBako.Core.Identity
  ( KeyLine
  , keyLineBytes
  , IdentityProblem (..)
  , readIdentity
  , firstKeyLine
  ) where

import Data.ByteString (ByteString)
import qualified Data.ByteString as B (dropWhile, dropWhileEnd, length, split, uncons)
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

-- | Go's strings.TrimSpace for ASCII whitespace (the key alphabet is ASCII).
trimSpace :: ByteString -> ByteString
trimSpace = B.dropWhileEnd ws . B.dropWhile ws
  where
    ws w = w == 32 || (w >= 9 && w <= 13) || w == 0x85 || w == 0xA0

firstKeyLine :: ByteString -> Maybe ByteString
firstKeyLine content = go (B.split 10 content)
  where
    go [] = Nothing
    go (l : ls) =
      let t = trimSpace l
       in case B.uncons t of
            Nothing -> go ls
            Just (35, _) -> go ls  -- '#'
            Just _ -> Just t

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
