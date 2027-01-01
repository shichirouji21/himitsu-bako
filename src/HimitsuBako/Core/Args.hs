-- parseGoInt, parseGoUint and underscoreOK in this module are derived from
-- src/strconv/atoi.go (ParseInt, ParseUint, underscoreOK) of Go's standard
-- library 1.23.12, which carries this notice:
--
-- Copyright (c) 2009 The Go Authors. All rights reserved.
--
-- Redistribution and use in source and binary forms, with or without
-- modification, are permitted provided that the following conditions are
-- met:
--
--    * Redistributions of source code must retain the above copyright
-- notice, this list of conditions and the following disclaimer.
--    * Redistributions in binary form must reproduce the above
-- copyright notice, this list of conditions and the following disclaimer
-- in the documentation and/or other materials provided with the
-- distribution.
--    * Neither the name of Google Inc. nor the names of its
-- contributors may be used to endorse or promote products derived from
-- this software without specific prior written permission.
--
-- THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS
-- "AS IS" AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT
-- LIMITED TO, THE IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR
-- A PARTICULAR PURPOSE ARE DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT
-- OWNER OR CONTRIBUTORS BE LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL,
-- SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT
-- LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES; LOSS OF USE,
-- DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER CAUSED AND ON ANY
-- THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY, OR TORT
-- (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE
-- OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.

-- | The command line (C1): Go's flag package for this flag set, and the
-- baseline's order of checks. Pure.
--
-- Go's flag stops at the first positional, accepts one or two dashes, the
-- forms @-flag=value@ and @-flag value@ for the integer flag, @=value@ only
-- for booleans, @--@ as terminator and @-@ as a positional. The integer
-- follows strconv.ParseInt(s, 0, 64): sign, base prefixes 0b 0o 0x and a
-- leading 0 for octal, underscores between digits when a base prefix or a
-- leading zero is present.
module HimitsuBako.Core.Args
  ( Request (..)
  , Mode (..)
  , Command (..)
  , IdentityCommand (..)
  , ArgError (..)
  , interpret
  , command
  , parseGoInt
  , GoIntError (..)
  , defaultTimeout
  ) where

import Data.ByteString (ByteString)
import qualified Data.ByteString as B (drop, elem, elemIndex, index, intercalate, length, null, take, uncons)
import qualified Data.ByteString.Char8 as BC (pack)
import Data.Char (ord, toLower)
import Data.Word (Word8)

import HimitsuBako.Core.Location (Platform (..))
import HimitsuBako.Core.Quote (goQuote)

defaultTimeout :: Integer
defaultTimeout = 30

-- | The commands on a store's identity, which only macOS has. The names are
-- those of files, as given.
data IdentityCommand
  = MigrateIdentity
  | BackupIdentity ByteString
  | RestoreIdentity ByteString
  deriving (Eq, Show)

data Mode = ModeSave | ModeDelete | ModeRename | ModeReveal | ModeIdentity IdentityCommand
  deriving (Eq, Show)

-- | What the arguments ask for once the flag checks have passed.
data Request
  = Help
  | Version
  | Act Mode Integer [ByteString]  -- ^ mode, timeout, positionals
  deriving (Eq, Show)

data Command
  = CmdSave
  | CmdDelete
  | CmdRename
  | CmdRevealFzf Integer
  | CmdRevealName ByteString Integer
  | CmdIdentity IdentityCommand
  deriving (Eq, Show)

data ArgError
  = FlagError ByteString  -- ^ the flag package's own line (printed with the usage)
  | ChooseOneAction
  | NegativeTimeout
  | ActionWithName Char
  | IdentityActionWithName ByteString
  deriving (Eq, Show)

data Var = VSave | VDelete | VRename | VHelp | VVersion | VTimeout | VMigrate | VBackup | VRestore
  deriving (Eq, Show)

-- | The flags that are defined: three more on macOS.
flagVar :: Platform -> ByteString -> Maybe Var
flagVar platform n = lookup n (table ++ [f | platform == MacOS, f <- ofIdentity])
  where
    ofIdentity = [(BC.pack "migrate", VMigrate), (BC.pack "backup", VBackup), (BC.pack "restore", VRestore)]
    table =
      [ (BC.pack "s", VSave), (BC.pack "save", VSave)
      , (BC.pack "d", VDelete), (BC.pack "delete", VDelete)
      , (BC.pack "r", VRename), (BC.pack "rename", VRename)
      , (BC.pack "h", VHelp), (BC.pack "help", VHelp)
      , (BC.pack "v", VVersion), (BC.pack "version", VVersion)
      , (BC.pack "timeout", VTimeout)
      ]

data Flags = Flags
  { fSave, fDelete, fRename, fHelp, fVersion, fMigrate :: Bool
  , fTimeout :: Integer
  , fBackup, fRestore :: Maybe ByteString
  }

-- | The flag checks in the baseline's order: parse, help, version, one
-- action, non-negative timeout.
interpret :: Platform -> [ByteString] -> Either ArgError Request
interpret platform args = do
  (fl, rest) <- parse platform (Flags False False False False False False defaultTimeout Nothing Nothing) args
  if fHelp fl
    then Right Help
    else
      if fVersion fl
        then Right Version
        else do
          let ofIdentity =
                [MigrateIdentity | fMigrate fl]
                  ++ [BackupIdentity f | Just f <- [fBackup fl]]
                  ++ [RestoreIdentity f | Just f <- [fRestore fl]]
              actions = length (filter id [fSave fl, fDelete fl, fRename fl]) + length ofIdentity
          if actions > 1
            then Left ChooseOneAction
            else
              if fTimeout fl < 0
                then Left NegativeTimeout
                else
                  let mode
                        | fSave fl = ModeSave
                        | fDelete fl = ModeDelete
                        | fRename fl = ModeRename
                        | (i : _) <- ofIdentity = ModeIdentity i
                        | otherwise = ModeReveal
                   in Right (Act mode (fTimeout fl) rest)

-- | After the store location is known: an action takes no name; the
-- positionals of a reveal join with one space.
command :: Mode -> Integer -> [ByteString] -> Either ArgError Command
command mode timeout rest = case mode of
  ModeSave -> noName 's' CmdSave
  ModeDelete -> noName 'd' CmdDelete
  ModeRename -> noName 'r' CmdRename
  ModeIdentity i
    | null rest -> Right (CmdIdentity i)
    | otherwise -> Left (IdentityActionWithName (flagOf i))
  ModeReveal
    | null rest -> Right (CmdRevealFzf timeout)
    | otherwise -> Right (CmdRevealName (B.intercalate (BC.pack " ") rest) timeout)
  where
    noName c r = if null rest then Right r else Left (ActionWithName c)
    flagOf i = BC.pack $ case i of
      MigrateIdentity -> "migrate"
      BackupIdentity _ -> "backup"
      RestoreIdentity _ -> "restore"

parse :: Platform -> Flags -> [ByteString] -> Either ArgError (Flags, [ByteString])
parse _ fl [] = Right (fl, [])
parse platform fl (s : more)
  | B.length s < 2 || B.index s 0 /= dash = Right (fl, s : more)
  | B.index s 1 == dash && B.length s == 2 = Right (fl, more)
  | otherwise =
      let minuses = if B.index s 1 == dash then 2 else 1
          name0 = B.drop minuses s
       in case B.uncons name0 of
            Just (c, _) | c /= dash && c /= equals -> flagNamed name0 more
            _ -> Left (FlagError (BC.pack "bad flag syntax: " <> s))
  where
    flagNamed name0 rest =
      let (name, value) = splitValue name0
       in case flagVar platform name of
            Nothing -> Left (FlagError (BC.pack "flag provided but not defined: -" <> name))
            Just VTimeout -> withValue name value rest $ \v rest' -> setTimeout name v >>= \t -> parse platform fl {fTimeout = t} rest'
            Just VBackup -> withValue name value rest $ \v -> parse platform fl {fBackup = Just v}
            Just VRestore -> withValue name value rest $ \v -> parse platform fl {fRestore = Just v}
            Just var -> do
              b <- case value of
                Nothing -> Right True
                Just v -> maybe (Left (FlagError (boolErr name v))) Right (parseGoBool v)
              parse platform (setBool var b fl) rest
    withValue name value rest k = case (value, rest) of
      (Just v, _) -> k v rest
      (Nothing, v : rest') -> k v rest'
      (Nothing, []) -> Left (FlagError (BC.pack "flag needs an argument: -" <> name))
    setTimeout name v = case parseGoInt v of
      Right t -> Right t
      Left e ->
        Left
          ( FlagError
              ( BC.pack "invalid value " <> goQuote v <> BC.pack " for flag -" <> name
                  <> BC.pack ": "
                  <> BC.pack (case e of GoSyntax -> "parse error"; GoRange -> "value out of range")
              )
          )
    boolErr name v = BC.pack "invalid boolean value " <> goQuote v <> BC.pack " for -" <> name <> BC.pack ": parse error"

-- | name=value: the first '=' after the first byte splits (Go: equals
-- cannot be first).
splitValue :: ByteString -> (ByteString, Maybe ByteString)
splitValue n = case B.elemIndex equals (B.drop 1 n) of
  Nothing -> (n, Nothing)
  Just i -> (B.take (i + 1) n, Just (B.drop (i + 2) n))

setBool :: Var -> Bool -> Flags -> Flags
setBool v b fl = case v of
  VSave -> fl {fSave = b}
  VDelete -> fl {fDelete = b}
  VRename -> fl {fRename = b}
  VHelp -> fl {fHelp = b}
  VVersion -> fl {fVersion = b}
  VMigrate -> fl {fMigrate = b}
  _ -> fl  -- the flags with a value

parseGoBool :: ByteString -> Maybe Bool
parseGoBool v
  | v `elem` map BC.pack ["1", "t", "T", "TRUE", "true", "True"] = Just True
  | v `elem` map BC.pack ["0", "f", "F", "FALSE", "false", "False"] = Just False
  | otherwise = Nothing

data GoIntError = GoSyntax | GoRange
  deriving (Eq, Show)

-- | strconv.ParseInt(s, 0, 64).
parseGoInt :: ByteString -> Either GoIntError Integer
parseGoInt s0
  | B.null s0 = Left GoSyntax
  | otherwise =
      let (neg, s) = case B.uncons s0 of
            Just (c, r) | c == plus -> (False, r)
            Just (c, r) | c == dash -> (True, r)
            _ -> (False, s0)
          cutoff = 2 ^ (63 :: Int) :: Integer
       in case parseGoUint s of
            Left GoSyntax -> Left GoSyntax
            Left GoRange -> Left GoRange
            Right un
              | not neg && un >= cutoff -> Left GoRange
              | neg && un > cutoff -> Left GoRange
              | otherwise -> Right (if neg then negate un else un)

-- | strconv.ParseUint(s, 0, 64), Go's order of errors included: an overflow
-- is reported as soon as it happens, the underscore rule after the digits.
parseGoUint :: ByteString -> Either GoIntError Integer
parseGoUint s0
  | B.null s0 = Left GoSyntax
  | otherwise = digits (0 :: Integer) False body
  where
    maxVal = 2 ^ (64 :: Int) - 1 :: Integer
    lower w = if w >= 65 && w <= 90 then w + 32 else w
    (base, body)
      | B.index s0 0 == zero =
          if B.length s0 >= 3 && lower (B.index s0 1) == ord8 'b'
            then (2, B.drop 2 s0)
            else
              if B.length s0 >= 3 && lower (B.index s0 1) == ord8 'o'
                then (8, B.drop 2 s0)
                else
                  if B.length s0 >= 3 && lower (B.index s0 1) == ord8 'x'
                    then (16, B.drop 2 s0)
                    else (8, B.drop 1 s0)
      | otherwise = (10 :: Integer, s0)
    cutoff = maxVal `div` base + 1
    digits n underscores b = case B.uncons b of
      Nothing
        | underscores && not (underscoreOK s0) -> Left GoSyntax
        | otherwise -> Right n
      Just (c, r)
        | c == underscore -> digits n True r
        | otherwise -> do
            d <- case () of
              _
                | c >= zero && c <= ord8 '9' -> Right (fromIntegral (c - zero))
                | lower c >= ord8 'a' && lower c <= ord8 'z' -> Right (fromIntegral (lower c - ord8 'a') + 10)
                | otherwise -> Left GoSyntax
            if d >= base
              then Left GoSyntax
              else
                if n >= cutoff
                  then Left GoRange
                  else
                    let n1 = n * base + d
                     in if n1 > maxVal then Left GoRange else digits n1 underscores r

-- | strconv's underscoreOK.
underscoreOK :: ByteString -> Bool
underscoreOK s1 = go start (B.drop skip s)
  where
    s = case B.uncons s1 of
      Just (c, r) | c == plus || c == dash -> r
      _ -> s1
    lower w = if w >= 65 && w <= 90 then w + 32 else w
    prefixed = B.length s >= 2 && B.index s 0 == zero && lower (B.index s 1) `B.elem` BC.pack "box"
    hex = prefixed && lower (B.index s 1) == ord8 'x'
    (start, skip) = if prefixed then ('0', 2) else ('^', 0)
    go saw b = case B.uncons b of
      Nothing -> saw /= '_'
      Just (c, r)
        | (c >= zero && c <= ord8 '9') || (hex && lower c >= ord8 'a' && lower c <= ord8 'f') -> go '0' r
        | c == underscore -> saw == '0' && go '_' r
        | saw == '_' -> False
        | otherwise -> go '!' r

ord8 :: Char -> Word8
ord8 = fromIntegral . ord . toLower

dash, equals, plus, zero, underscore :: Word8
dash = 45
equals = 61
plus = 43
zero = 48
underscore = 95
