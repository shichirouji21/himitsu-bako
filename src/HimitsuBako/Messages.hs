-- | Typed failures and the user-facing text for them (pure). Messages keep
-- the baseline's wording where a baseline message exists; paths and names
-- are quoted with Go's @%q@ rules. No message contains secret values.
module HimitsuBako.Messages
  ( Failure (..)
  , renderFailure
  , usageText
  , versionText
  , appVersion
  , savedNotice
  , deletedNotice
  , renamedNotice
  , alreadyNamedNotice
  , creatingIdentityNotice
  , skippingWarning
  , clearScheduledNotice
  , clearNotScheduledWarning
  , noMatchingReaderWarning
  , incompleteCleanupWarning
  ) where

import Data.ByteString (ByteString)
import HimitsuBako.Cli (FlagError (..), IntError (..), UsageError (..), defaultTimeoutSeconds)
import qualified Data.ByteString.Char8 as BC
import HimitsuBako.GoText (goQuote)
import HimitsuBako.Location (LocationError (..))
import HimitsuBako.Name (NameError (..))
import Numeric.Natural (Natural)

appVersion :: String
appVersion = "1.1.0"

data Failure
  = FlagFailure FlagError
  | UsageFailure UsageError
  | LocationFailure LocationError
  | NameFailure NameError
  | PromptReadFailed String
  | NoSecretsYet
  | SecretsDirUnreadable String
  | IdentityUnreadable ByteString String
  | IdentityNotRegular ByteString
  | IdentityHasNoKey ByteString
  | IdentityInvalid ByteString
  | IdentityNotPrivate ByteString String
  | IdentityMissingWithSecrets ByteString
  | RedirectedSecretsNeedIdentity ByteString
  | IdentityChanged
  | DirectoryCreateFailed ByteString String
  | DirectoryNotPrivate ByteString String
  | DirectoryUnsuitable ByteString
  | RecipientNotRegular ByteString
  | RecipientDependency ByteString
  | RecipientWriteFailed String
  | StoreBusy
  | StoreChanged
  | AgeMissing
  | AgeFailure String
  | RecordDependency ByteString
  | EntryUnresolved ByteString
  | SecretNotFound ByteString
  | SecretAlreadyExists ByteString
  | SecretChanged ByteString
  | InvalidPayload ByteString
  | DecryptFailedFor ByteString String
  | WriteFailed String
  | DeleteFailed ByteString String
  | FzfMissing
  | NoReadableSecrets
  | NoSecretSelected
  | InvalidSelection
  | ClipboardEmpty
  | NoClipboardReader
  | NoClipboardWriter
  | ClipboardToolFailed String String
  deriving stock (Eq, Show)

q :: ByteString -> String
q = goQuote

renderFailure :: Failure -> String
renderFailure = \case
  FlagFailure e -> renderFlagError e
  UsageFailure e -> case e of
    ChooseOneAction -> "choose only one action"
    NegativeTimeout -> "--timeout must not be negative"
    TimeoutTooLarge -> "--timeout must not exceed 9223372036 seconds"
    SaveTakesNoName -> "-s does not accept a secret name"
    DeleteTakesNoName -> "-d does not accept a secret name"
    RenameTakesNoName -> "-r does not accept a secret name"
  LocationFailure e ->
    "could not resolve user config directory: " ++ case e of
      NeitherXdgNorHome -> "neither $XDG_CONFIG_HOME nor $HOME are defined"
      XdgConfigHomeRelative -> "path in $XDG_CONFIG_HOME is relative"
      HomeUndefined -> "$HOME is not defined"
      AppDataUndefined -> "%AppData% is not defined"
  NameFailure EmptyName -> "secret name must not be empty"
  NameFailure NameHasTabOrNewline -> "secret name must not contain tabs or newlines"
  PromptReadFailed why -> "failed to read secret name: " ++ why
  NoSecretsYet -> "no secrets saved yet"
  SecretsDirUnreadable why -> "could not read secrets directory: " ++ why
  IdentityUnreadable path why -> "could not read identity file " ++ q path ++ ": " ++ why
  IdentityNotRegular path -> "identity file " ++ q path ++ " is not a regular file"
  IdentityHasNoKey path -> "identity file " ++ q path ++ " does not contain an age identity"
  IdentityInvalid path -> "identity file " ++ q path ++ " contains an invalid age identity"
  IdentityNotPrivate path why ->
    "refusing to modify the store: identity file " ++ q path ++ " is not private (" ++ why ++ ")"
  IdentityMissingWithSecrets path ->
    "identity file "
      ++ q path
      ++ " is missing but encrypted secrets exist; refusing to create a new identity (restore the original identity.txt)"
  RedirectedSecretsNeedIdentity path ->
    "the secrets directory " ++ q path ++ " is a redirect; refusing to create a new identity for it (configure the existing identity.txt first)"
  IdentityChanged -> "the identity changed while saving; nothing was saved"
  DirectoryCreateFailed path why -> "could not create store directory " ++ q path ++ ": " ++ why
  DirectoryNotPrivate path why -> "refusing to write to store directory " ++ q path ++ ": not private (" ++ why ++ ")"
  DirectoryUnsuitable path -> "store directory " ++ q path ++ " is not a directory"
  RecipientNotRegular path -> "recipient file " ++ q path ++ " is not a regular file; refusing to replace it"
  RecipientDependency path ->
    "refusing to replace recipient file " ++ q path ++ ": the identity or a secret file depends on it through a link"
  RecipientWriteFailed why -> "failed to write age recipient: " ++ why
  StoreBusy -> "the secret store is busy; try again"
  StoreChanged -> "a secret file changed while it was being read; nothing was modified, try again"
  AgeMissing -> "age is not installed. Install age (https://age-encryption.org), for example: brew install age or apt install age"
  AgeFailure why -> why
  RecordDependency path ->
    "refusing to modify the store: another entry depends on " ++ q path ++ " through a symbolic link"
  EntryUnresolved path ->
    "refusing to modify the store: cannot establish which directory entry " ++ q path ++ " is or where it leads, so its dependencies are unknown"
  SecretNotFound name -> "secret " ++ q name ++ " was not found"
  SecretAlreadyExists name -> "secret " ++ q name ++ " already exists"
  SecretChanged name -> "secret " ++ q name ++ " changed after it was selected; nothing was modified"
  InvalidPayload name -> "secret " ++ q name ++ " has invalid payload"
  DecryptFailedFor name why -> "failed to decrypt " ++ q name ++ ": " ++ why
  WriteFailed why -> "failed to save the secret: " ++ why
  DeleteFailed name why -> "failed to delete " ++ q name ++ ": " ++ why
  FzfMissing -> "fzf is not installed. Install fzf, for example: brew install fzf, apt install fzf, or dnf install fzf"
  NoReadableSecrets -> "no readable secrets found"
  NoSecretSelected -> "no secret selected"
  InvalidSelection -> "invalid secret selection"
  ClipboardEmpty -> "clipboard is empty"
  NoClipboardReader ->
    "no clipboard reader found. Install pbpaste, wl-paste, xclip, xsel, or run from Windows with powershell.exe available"
  NoClipboardWriter ->
    "no clipboard writer found. Install pbcopy, wl-copy, xclip, xsel, or run from Windows with powershell.exe/clip.exe available"
  ClipboardToolFailed tool why -> "clipboard tool " ++ tool ++ " failed: " ++ why

renderFlagError :: FlagError -> String
renderFlagError = \case
  BadFlagSyntax arg -> "bad flag syntax: " ++ BC.unpack arg
  UndefinedFlag name -> "flag provided but not defined: -" ++ BC.unpack name
  InvalidBool name value -> "invalid boolean value " ++ q value ++ " for -" ++ BC.unpack name ++ ": parse error"
  MissingArgument name -> "flag needs an argument: -" ++ BC.unpack name
  InvalidInt name value e ->
    "invalid value " ++ q value ++ " for flag -" ++ BC.unpack name ++ ": " ++ case e of
      IntRange -> "value out of range"
      IntSyntax -> "parse error"

usageText :: String -> String
usageText prog =
  unlines
    [ "Usage: " ++ prog ++ " [-s|-d|-r|name] [--timeout=N]"
    , ""
    , "With no argument, reveal a saved secret with fzf."
    , "  name           Reveal the exact secret name without fzf."
    , "  -s, --save     Save the current clipboard as an encrypted secret."
    , "  -d, --delete   Delete a secret with fzf."
    , "  -r, --rename   Rename a secret with fzf."
    , "  --timeout=N    Clear the clipboard N seconds after reveal (default " ++ show defaultTimeoutSeconds ++ ", 0 disables)."
    , "  -v, --version  Print version and exit."
    , "  -h, --help     Show this help."
    , ""
    , "Environment variables:"
    , "  SECRET_STORE_DIR  Override the encrypted secret store directory."
    ]

versionText :: String
versionText = "himitsu-bako " ++ appVersion ++ "\n"

savedNotice, deletedNotice :: ByteString -> String
savedNotice name = "Saved " ++ q name ++ ".\n"
deletedNotice name = "Deleted " ++ q name ++ ".\n"

renamedNotice :: ByteString -> ByteString -> String
renamedNotice old new = "Renamed " ++ q old ++ " to " ++ q new ++ ".\n"

alreadyNamedNotice :: ByteString -> String
alreadyNamedNotice name = "Secret is already named " ++ q name ++ ".\n"

-- | The path is printed verbatim, as the baseline's @%s@ did.
creatingIdentityNotice :: FilePath -> String
creatingIdentityNotice path = "Creating local age identity at " ++ path ++ "\n"

skippingWarning :: ByteString -> String
skippingWarning path = "Warning: skipping unreadable secret file " ++ q path ++ "\n"

clearScheduledNotice :: Natural -> String
clearScheduledNotice seconds = "Clipboard will be cleared in " ++ show seconds ++ "s.\n"

clearNotScheduledWarning :: String -> String
clearNotScheduledWarning why = "Warning: could not schedule clipboard clear: " ++ why ++ "\n"

noMatchingReaderWarning :: String -> String
noMatchingReaderWarning tool =
  "Warning: the clipboard will not be cleared automatically: no clipboard reader matches " ++ tool ++ "\n"

incompleteCleanupWarning :: Int -> String
incompleteCleanupWarning n =
  "Warning: saved, but " ++ show n ++ " older duplicate secret file(s) could not be removed\n"
