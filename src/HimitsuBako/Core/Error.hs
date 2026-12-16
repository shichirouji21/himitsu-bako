-- | Typed errors of the application and their exact texts (C3, D2, D4, D9).
module HimitsuBako.Core.Error
  ( AppError (..)
  , OsError (..)
  , OsErrorKind (..)
  , ToolFailure (..)
  , renderError
  , renderOsError
  , renderToolFailure
  , usage
  , versionLine
  ) where

import Data.ByteString (ByteString)
import qualified Data.ByteString.Char8 as BC (pack)

import HimitsuBako.Core.Args (ArgError (..))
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
  = NotFound  -- ^ ENOENT
  | Denied  -- ^ EACCES, EPERM
  | WrongType  -- ^ ENOTDIR, EISDIR, ELOOP and other trouble with this path
  | Exhausted  -- ^ EMFILE, ENFILE, ENOMEM, ENOSPC: the system, not the file
  | Hardware  -- ^ EIO
  | OtherOs
  deriving (Eq, Show)

renderOsError :: OsError -> ByteString
renderOsError e = osOp e <> BC.pack " " <> osPath e <> BC.pack ": " <> osCause e

-- | A child tool that did not succeed.
data ToolFailure
  = ExitStatus Int
  | KilledBy ByteString  -- ^ Go's name of the signal ("killed", "terminated", ...)
  | StartFailed ByteString
  deriving (Eq, Show)

renderToolFailure :: ToolFailure -> ByteString
renderToolFailure t = case t of
  ExitStatus n -> BC.pack ("exit status " ++ show n)
  KilledBy s -> BC.pack "signal: " <> s
  StartFailed s -> s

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
  deriving (Eq, Show)

usage :: ByteString -> ByteString
usage prog =
  mconcat
    [ BC.pack "Usage: ", prog, BC.pack " [--timeout=N] [-s|-d|-r|name]\n"
    , BC.pack "\n"
    , BC.pack "With no argument, reveal a saved secret with fzf.\n"
    , BC.pack "  name           Reveal the exact secret name without fzf.\n"
    , BC.pack "  -s, --save     Save the current clipboard as an encrypted secret.\n"
    , BC.pack "  -d, --delete   Delete a secret with fzf.\n"
    , BC.pack "  -r, --rename   Rename a secret with fzf.\n"
    , BC.pack "  --timeout=N    Clear the clipboard N seconds after reveal (default 30, 0 disables).\n"
    , BC.pack "  -v, --version  Print version and exit.\n"
    , BC.pack "  -h, --help     Show this help.\n"
    , BC.pack "\n"
    , BC.pack "Environment variables:\n"
    , BC.pack "  SECRET_STORE_DIR  Override the encrypted secret store directory.\n"
    ]

versionLine :: ByteString
versionLine = BC.pack "himitsu-bako 2.0.0\n"

-- | The whole stderr text of an error, "Error: ...\n" included; a flag error
-- carries the flag package's line and the usage before it.
renderError :: ByteString -> AppError -> ByteString
renderError prog e = case e of
  ArgErr (FlagError line) -> line <> nl <> usage prog <> err line
  _ -> err (text e)
  where
    nl = BC.pack "\n"
    err t = BC.pack "Error: " <> t <> nl
    s = BC.pack
    q = goQuote
    text x = case x of
      ArgErr (FlagError l) -> l
      ArgErr ChooseOneAction -> s "choose only one action"
      ArgErr NegativeTimeout -> s "--timeout must not be negative"
      ArgErr (ActionWithName c) -> s ('-' : c : " does not accept a secret name")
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
