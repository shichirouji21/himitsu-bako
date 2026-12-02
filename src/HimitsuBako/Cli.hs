-- | Command-line grammar compatible with the Go 1.1.0 baseline, which used
-- Go's @flag@ package: one or two dashes, @name=value@, explicit boolean
-- values, a separated value for @-timeout@, flags before positionals and
-- @--@ as terminator. Everything here is pure.
module HimitsuBako.Cli
  ( Options (..)
  , FlagError (..)
  , IntError (..)
  , parseOptions
  , parseGoInt
  , Request (..)
  , UsageError (..)
  , Action (..)
  , interpretOptions
  , selectAction
  , defaultTimeoutSeconds
  , maxTimeoutSeconds
  ) where

import Data.ByteString (ByteString)
import qualified Data.ByteString as B
import qualified Data.ByteString.Char8 as BC
import Data.Char (isDigit, toLower)
import Numeric.Natural (Natural)

data Options = Options
  { optSave :: Bool
  , optDelete :: Bool
  , optRename :: Bool
  , optHelp :: Bool
  , optVersion :: Bool
  , optTimeout :: Integer
  , optPositionals :: [ByteString]
  }
  deriving stock (Eq, Show)

defaultTimeoutSeconds :: Integer
defaultTimeoutSeconds = 30

-- | The largest whole number of seconds representable by Go's signed
-- nanosecond duration; larger values wrapped in the baseline.
maxTimeoutSeconds :: Integer
maxTimeoutSeconds = 9223372036

data FlagError
  = BadFlagSyntax ByteString
  | UndefinedFlag ByteString
  | InvalidBool ByteString ByteString
  | MissingArgument ByteString
  | InvalidInt ByteString ByteString IntError
  deriving stock (Eq, Show)

data IntError = IntSyntax | IntRange
  deriving stock (Eq, Show)

defaultOptions :: Options
defaultOptions = Options False False False False False defaultTimeoutSeconds []

data FlagKind = BoolFlag (Options -> Bool -> Options) | TimeoutFlag

flagKind :: ByteString -> Maybe FlagKind
flagKind = \case
  "s" -> Just (BoolFlag (\o v -> o {optSave = v}))
  "save" -> Just (BoolFlag (\o v -> o {optSave = v}))
  "d" -> Just (BoolFlag (\o v -> o {optDelete = v}))
  "delete" -> Just (BoolFlag (\o v -> o {optDelete = v}))
  "r" -> Just (BoolFlag (\o v -> o {optRename = v}))
  "rename" -> Just (BoolFlag (\o v -> o {optRename = v}))
  "h" -> Just (BoolFlag (\o v -> o {optHelp = v}))
  "help" -> Just (BoolFlag (\o v -> o {optHelp = v}))
  "v" -> Just (BoolFlag (\o v -> o {optVersion = v}))
  "version" -> Just (BoolFlag (\o v -> o {optVersion = v}))
  "timeout" -> Just TimeoutFlag
  _ -> Nothing

parseOptions :: [ByteString] -> Either FlagError Options
parseOptions = go defaultOptions
  where
    go opts [] = Right opts
    go opts (arg : rest)
      | B.length arg < 2 || BC.head arg /= '-' = Right opts {optPositionals = arg : rest}
      | arg == "--" = Right opts {optPositionals = rest}
      | otherwise = do
          let body = if BC.index arg 1 == '-' then B.drop 2 arg else B.drop 1 arg
          case BC.uncons body of
            Nothing -> Left (BadFlagSyntax arg)
            Just (c, _) | c == '-' || c == '=' -> Left (BadFlagSyntax arg)
            _ -> pure ()
          let (name, value) = splitValue body
          case flagKind name of
            Nothing -> Left (UndefinedFlag name)
            Just (BoolFlag set) -> case value of
              Nothing -> go (set opts True) rest
              Just v -> case parseGoBool v of
                Just b -> go (set opts b) rest
                Nothing -> Left (InvalidBool name v)
            Just TimeoutFlag -> case (value, rest) of
              (Just v, _) -> setTimeout name v rest
              (Nothing, v : rest') -> setTimeout name v rest'
              (Nothing, []) -> Left (MissingArgument name)
      where
        setTimeout name v rest' = case parseGoInt v of
          Right n -> go opts {optTimeout = n} rest'
          Left e -> Left (InvalidInt name v e)
    -- Go searches for '=' from the second character of the name.
    splitValue body = case BC.elemIndex '=' (B.drop 1 body) of
      Just i -> (B.take (i + 1) body, Just (B.drop (i + 2) body))
      Nothing -> (body, Nothing)

parseGoBool :: ByteString -> Maybe Bool
parseGoBool v
  | v `elem` ["1", "t", "T", "TRUE", "true", "True"] = Just True
  | v `elem` ["0", "f", "F", "FALSE", "false", "False"] = Just False
  | otherwise = Nothing

-- | Go's @strconv.ParseInt(s, 0, 64)@: optional sign, base prefixes
-- @0b@, @0o@, @0x@ or a leading @0@ for octal, and underscores between
-- digits when the base comes from the prefix rules.
parseGoInt :: ByteString -> Either IntError Integer
parseGoInt s0 = do
  let str = BC.unpack s0
  (negative, unsignedPart) <- case str of
    "" -> Left IntSyntax
    ('+' : r) -> Right (False, r)
    ('-' : r) -> Right (True, r)
    r -> Right (False, r)
  magnitude <- parseUnsigned unsignedPart
  let value = if negative then negate magnitude else magnitude
  if value > 9223372036854775807 || value < -9223372036854775808
    then Left IntRange
    else Right value
  where
    parseUnsigned "" = Left IntSyntax
    parseUnsigned s = do
      let (base, digits) = case s of
            ('0' : c : r) | toLower c == 'b', not (null r) -> (2, r)
            ('0' : c : r) | toLower c == 'o', not (null r) -> (8, r)
            ('0' : c : r) | toLower c == 'x', not (null r) -> (16, r)
            ('0' : r) -> (8, r)
            _ -> (10 :: Integer, s)
      -- Digits are consumed left to right; an invalid digit or an
      -- overflow ends the scan with Go's error at that point.
      let accumulate acc c
            | c == '_' = Right acc
            | otherwise = do
                d <- digitValue base c
                let next = acc * base + d
                if next > 18446744073709551615 then Left IntRange else Right next
      n <- foldl (\acc c -> acc >>= (`accumulate` c)) (Right 0) digits
      if '_' `elem` digits && not (underscoreOK s)
        then Left IntSyntax
        else Right n
    digitValue base c
      | isDigit c, toInteger (fromEnum c - fromEnum '0') < base = Right (toInteger (fromEnum c - fromEnum '0'))
      | lc >= 'a' && lc <= 'z', toInteger (fromEnum lc - fromEnum 'a' + 10) < base =
          Right (toInteger (fromEnum lc - fromEnum 'a' + 10))
      | otherwise = Left IntSyntax
      where
        lc = toLower c

-- | Go's @underscoreOK@ over the unsigned part.
underscoreOK :: String -> Bool
underscoreOK s =
  let (start, hex, rest) = case s of
        ('0' : c : r) | toLower c `elem` ("box" :: String) -> ('0', toLower c == 'x', r)
        _ -> ('^', False, s)
      step saw c
        | isDigit c || (hex && toLower c >= 'a' && toLower c <= 'f') = Just '0'
        | c == '_' = if saw /= '0' then Nothing else Just '_'
        | saw == '_' = Nothing
        | otherwise = Just '!'
      walk saw [] = saw /= '_'
      walk saw (c : cs) = maybe False (`walk` cs) (step saw c)
   in walk start rest

data Request
  = ShowHelp
  | ShowVersion
  | RunAction Options
  deriving stock (Eq, Show)

data UsageError
  = ChooseOneAction
  | NegativeTimeout
  | TimeoutTooLarge
  | SaveTakesNoName
  | DeleteTakesNoName
  | RenameTakesNoName
  deriving stock (Eq, Show)

-- | Precedence: help, version, conflicting actions, timeout bounds.
interpretOptions :: Options -> Either UsageError Request
interpretOptions opts
  | optHelp opts = Right ShowHelp
  | optVersion opts = Right ShowVersion
  | length (filter id [optSave opts, optDelete opts, optRename opts]) > 1 = Left ChooseOneAction
  | optTimeout opts < 0 = Left NegativeTimeout
  | optTimeout opts > maxTimeoutSeconds = Left TimeoutTooLarge
  | otherwise = Right (RunAction opts)

data Action
  = SaveSecret
  | DeleteSecret
  | RenameSecret
  | RevealWithPicker Natural
  | RevealExact ByteString Natural
  deriving stock (Eq, Show)

-- | Positional checks happen after store resolution in the baseline, so
-- they are a separate step.
selectAction :: Options -> Either UsageError Action
selectAction opts
  | optSave opts = noPositionals SaveTakesNoName SaveSecret
  | optDelete opts = noPositionals DeleteTakesNoName DeleteSecret
  | optRename opts = noPositionals RenameTakesNoName RenameSecret
  | null (optPositionals opts) = Right (RevealWithPicker timeout)
  | otherwise = Right (RevealExact (B.intercalate " " (optPositionals opts)) timeout)
  where
    timeout = fromInteger (max 0 (optTimeout opts))
    noPositionals err action
      | null (optPositionals opts) = Right action
      | otherwise = Left err
