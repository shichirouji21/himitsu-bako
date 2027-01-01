-- | Typed errors of the application and their exact texts (C3, D2, D4, D9).
module HimitsuBako.Core.Error
  ( AppError (..)
  , OsError (..)
  , OsErrorKind (..)
  , ToolFailure (..)
  , a5Unreadable
  , ioCause
  , errorText
  , renderError
  , renderOsError
  , renderToolFailure
  , usage
  , versionLine
  ) where

import Data.ByteString (ByteString)
import qualified Data.ByteString.Char8 as BC (pack)

import HimitsuBako.Core.Args (ArgError (..))
import HimitsuBako.Core.Location (Platform (..))
import HimitsuBako.Core.Name (NameError (..))
import HimitsuBako.Core.Quote (goQuote)

-- | An operating-system error as Go renders it: "op path: cause".
data OsError = OsError
  { osOp :: ByteString
  , osPath :: ByteString
  , osCause :: ByteString  -- ^ the errno text, lower case as Go writes it
  , osKind :: OsErrorKind
  }
  deriving (Eq, Show)

-- | What the error says about the file, for A5's two classes.
data OsErrorKind
  = NotFound  -- ^ ENOENT (a dangling link included)
  | Denied  -- ^ EACCES, EPERM
  | LinkLoop  -- ^ ELOOP: a link that cannot be followed
  | NotRegular  -- ^ the file is not a regular file, or not an age file
  | OtherOs  -- ^ anything else: the system's trouble (EIO, EMFILE, ENOMEM, ...), not the file's
  deriving (Eq, Show)

-- | A5's allow-list: a record is unreadable only when it is absent, not
-- permitted, not a regular (age) file, or a link that cannot be followed;
-- every other error of the command's own open or read is a tool failure.
a5Unreadable :: OsErrorKind -> Bool
a5Unreadable k = k `elem` [NotFound, Denied, LinkLoop, NotRegular]

-- | The system's text of an error as Go writes it, from GHC's rendering of an
-- IOException ("...: <type> (<strerror>)"): the text in the last parentheses,
-- first letter in lower case; without parentheses, the text after the last
-- ": ".
ioCause :: String -> ByteString
ioCause shown = BC.pack (lowerFirst inner)
  where
    inner = case break (== '(') (reverse shown) of
      (r, _ : _) | not (null r) -> takeWhile (/= ')') (reverse r)
      _ -> lastPart shown
    lastPart t = case breakOnColon (reverse t) of
      Just r -> reverse r
      Nothing -> t
    breakOnColon r = case break (== ':') r of
      (before, _ : _) -> Just (dropWhileEnd' before)
      _ -> Nothing
    dropWhileEnd' = reverse . dropWhile (== ' ') . reverse
    lowerFirst (c : cs) | c >= 'A' && c <= 'Z' = toEnum (fromEnum c + 32) : cs
    lowerFirst cs = cs

renderOsError :: OsError -> ByteString
renderOsError e = osOp e <> BC.pack " " <> osPath e <> BC.pack ": " <> osCause e

-- | A child tool that did not succeed.
data ToolFailure
  = ExitStatus Int
  | KilledBy ByteString  -- ^ Go's name of the signal ("killed", "terminated", ...)
  | StartFailed ByteString  -- ^ "fork/exec <path>: <cause>"
  | OutputFailed ByteString  -- ^ reading the tool's output failed (a tool failure, A5)
  | TimedOut  -- ^ the tool did not finish within the cleaner's bound (CL4); it was ended
  deriving (Eq, Show)

renderToolFailure :: ToolFailure -> ByteString
renderToolFailure t = case t of
  ExitStatus n -> BC.pack ("exit status " ++ show n)
  KilledBy s -> BC.pack "signal: " <> s
  StartFailed s -> s
  OutputFailed s -> s
  TimedOut -> BC.pack "did not finish in time"

data AppError
  = ArgErr ArgError
  | ConfigDir ByteString  -- ^ cause after "could not resolve user config directory: "
  | CreateStoreDir OsError
  | IdentityRead OsError  -- ^ printed as the OS error itself
  | IdentityInvalid ByteString ByteString  -- ^ path, cause
  | IdentityEmpty ByteString
  | IdentityWrite ByteString  -- ^ cause after "failed to write age identity: "
  | IdentityMissingWithSecrets ByteString  -- ^ D4
  | IdentityDanglingLink ByteString  -- ^ D6
  | RecipientWrite ByteString  -- ^ cause after "failed to write age recipient: "
  | RecipientIsIdentity ByteString  -- ^ W3
  | NoSecretsYet
  | SecretsDirUnreadable OsError
  | ClipboardEmpty
  | NoReader
  | NoWriter
  | ToolFailed ToolFailure  -- ^ a clipboard tool
  | AgeMissing
  | AgeFailed ByteString
  | NotFoundName ByteString
  | NoReadable
  | FzfMissing
  | NoSelection
  | InvalidSelection
  | DecryptFailed ByteString ByteString  -- ^ name, cause
  | InvalidPayload ByteString
  | DeleteFailed ByteString OsError
  | AlreadyExists ByteString
  | RenameFailed ByteString ByteString  -- ^ name, cause
  | ReadNameFailed ByteString
  | BadName NameError
  | OsFailure OsError  -- ^ an OS error printed as it is
  | RawFailure ByteString  -- ^ a cause printed as it is
  | Internal  -- ^ an exception the design does not expect (INV-07: never GHC's text)
  deriving (Eq, Show)

usage :: Platform -> ByteString -> ByteString
usage platform prog =
  mconcat $
    [ BC.pack "Usage: ", prog, BC.pack " [--timeout=N] [-s|-d|-r|name]\n"
    , BC.pack "\n"
    , BC.pack "With no argument, reveal a saved secret with fzf.\n"
    , BC.pack "  name           Reveal the exact secret name without fzf.\n"
    , BC.pack "  -s, --save     Save the current clipboard as an encrypted secret.\n"
    , BC.pack "  -d, --delete   Delete a secret with fzf.\n"
    , BC.pack "  -r, --rename   Rename a secret with fzf.\n"
    , BC.pack "  --timeout=N    Clear the clipboard N seconds after reveal (default 30, 0 disables).\n"
    ]
    ++ [ofIdentity | platform == MacOS]
    ++
    [ BC.pack "  -v, --version  Print version and exit.\n"
    , BC.pack "  -h, --help     Show this help.\n"
    , BC.pack "\n"
    , BC.pack "Environment variables:\n"
    , BC.pack "  SECRET_STORE_DIR  Override the encrypted secret store directory.\n"
    ]
  where
    ofIdentity =
      BC.pack
        "  --migrate      Protect the store's identity with this Mac's Secure Enclave.\n\
        \  --backup FILE  Write a backup of the identity, encrypted with a passphrase.\n\
        \  --restore FILE Restore the identity from such a backup.\n"

versionLine :: ByteString
versionLine = BC.pack "himitsu-bako 2.0.3\n"

-- | The whole stderr text of an error, "Error: ...\n" included; a flag error
-- carries the flag package's line and the usage before it.
renderError :: Platform -> ByteString -> AppError -> ByteString
renderError platform prog e = case e of
  ArgErr (FlagError line) -> line <> nl <> usage platform prog <> err line
  _ -> err (errorText e)
  where
    nl = BC.pack "\n"
    err t = BC.pack "Error: " <> t <> nl

-- | The text of an error alone.
errorText :: AppError -> ByteString
errorText x = case x of
    ArgErr (FlagError l) -> l
    ArgErr ChooseOneAction -> s "choose only one action"
    ArgErr NegativeTimeout -> s "--timeout must not be negative"
    ArgErr (ActionWithName c) -> s ('-' : c : " does not accept a secret name")
    ArgErr (IdentityActionWithName f) -> s "--" <> f <> s " does not accept a secret name"
    ConfigDir c -> s "could not resolve user config directory: " <> c
    CreateStoreDir o -> s "could not create store directory: " <> renderOsError o
    IdentityRead o -> renderOsError o
    IdentityInvalid p c -> s "identity file " <> q p <> s " contains an invalid age identity: " <> c
    IdentityEmpty p -> s "identity file " <> q p <> s " does not contain an age identity"
    IdentityWrite c -> s "failed to write age identity: " <> c
    IdentityMissingWithSecrets p ->
      s "identity file " <> q p
        <> s " is missing but the store contains secrets; restore the identity file, or move the old secret files away to start a new store"
    IdentityDanglingLink p ->
      s "identity file " <> q p <> s " is a symbolic link to a missing file; restore its target or remove the link"
    RecipientWrite c -> s "failed to write age recipient: " <> c
    RecipientIsIdentity p ->
      s "recipient file " <> q p <> s " is the identity file; remove it and save again"
    NoSecretsYet -> s "no secrets saved yet"
    SecretsDirUnreadable o -> s "could not read secrets directory: " <> renderOsError o
    ClipboardEmpty -> s "clipboard is empty"
    NoReader -> s "no clipboard reader found. Install pbpaste, wl-paste, xclip, or xsel"
    NoWriter -> s "no clipboard writer found. Install pbcopy, wl-copy, xclip, or xsel"
    ToolFailed t -> renderToolFailure t
    AgeMissing -> s "age is not installed. Install age, for example: brew install age, apt install age, or dnf install age"
    AgeFailed c -> s "age failed: " <> c
    NotFoundName n -> s "secret " <> q n <> s " was not found"
    NoReadable -> s "no readable secrets found"
    FzfMissing -> s "fzf is not installed. Install fzf, for example: brew install fzf, apt install fzf, or dnf install fzf"
    NoSelection -> s "no secret selected"
    InvalidSelection -> s "invalid secret selection"
    DecryptFailed n c -> s "failed to decrypt " <> q n <> s ": " <> c
    InvalidPayload n -> s "secret " <> q n <> s " has invalid payload"
    DeleteFailed n o -> s "failed to delete " <> q n <> s ": " <> renderOsError o
    AlreadyExists n -> s "secret " <> q n <> s " already exists"
    RenameFailed n c -> s "failed to rename " <> q n <> s ": " <> c
    ReadNameFailed c -> s "failed to read secret name: " <> c
    BadName NameEmpty -> s "secret name must not be empty"
    BadName NameHasTabOrNewline -> s "secret name must not contain tabs or newlines"
    OsFailure o -> renderOsError o
    RawFailure c -> c
    Internal -> s "internal error"
  where
    s = BC.pack
    q = goQuote
