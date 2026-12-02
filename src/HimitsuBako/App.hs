-- | The command-line application: parse, resolve the store, run the action
-- and report. Pure decisions live in the modules this one composes.
module HimitsuBako.App
  ( main
  ) where

import Control.Concurrent (myThreadId, throwTo)
import Control.Exception (AsyncException (..), Exception, catch, fromException, throwIO, try)
import qualified Data.ByteString as B
import qualified Data.ByteString.Char8 as BC
import Data.List (sortOn)
import HimitsuBako.Age (Identity, locateAgeTools)
import HimitsuBako.Backend (Backend, toolProgram, writerTool, matchingReader)
import HimitsuBako.Cleaner
import HimitsuBako.CleanerPolicy (ScheduleDecision (..), planCleaner)
import HimitsuBako.Cli
import HimitsuBako.Clipboard
import HimitsuBako.Location
import HimitsuBako.Messages
import HimitsuBako.Name
import HimitsuBako.Payload
import HimitsuBako.Picker
import HimitsuBako.Platform (boundDescriptorLimit, dieBySignal, installTerminationHandlers, interruptSignal, osFamily, rawArgument)
import HimitsuBako.Store
import Numeric.Natural (Natural)
import System.Environment (getArgs, getExecutablePath, getProgName, lookupEnv)
import System.Exit (ExitCode (..), exitWith)
import System.IO
import System.IO.Error (isEOFError)

-- | A termination signal delivered to the main thread.
newtype Terminated = Terminated Int
  deriving stock (Show)

instance Exception Terminated

main :: IO ()
main = do
  boundDescriptorLimit
  args <- getArgs
  case args of
    [a] | a == workerArgument -> runWorker >>= exitWith
    _ -> do
      configureStreams
      mainThread <- myThreadId
      installTerminationHandlers (throwTo mainThread . Terminated)
      code <- runCli args `catch` interrupted
      exitWith code
  where
    -- Cleanup has run while the exception unwound; now end by the same
    -- signal, as the baseline did.
    interrupted e = case fromException e of
      Just UserInterrupt -> endBy interruptSignal
      _ -> case fromException e of
        Just (Terminated sig) -> endBy sig
        Nothing -> throwIO e
    endBy sig = do
      hFlush stdout
      hFlush stderr
      dieBySignal sig
      pure (ExitFailure (128 + sig))

-- | Text output is UTF-8; names and paths that are not valid UTF-8 are
-- written back as their original bytes.
configureStreams :: IO ()
configureStreams = do
  enc <- mkTextEncoding "UTF-8//ROUNDTRIP"
  hSetEncoding stdout enc
  hSetEncoding stderr enc
  hSetBinaryMode stdin True

say :: String -> IO ()
say = hPutStr stderr

failWith :: Failure -> IO ExitCode
failWith f = do
  say ("Error: " ++ renderFailure f ++ "\n")
  pure (ExitFailure 1)

runCli :: [String] -> IO ExitCode
runCli args = do
  prog <- getProgName
  rawArgs <- mapM rawArgument args
  case parseOptions rawArgs of
    Left e -> do
      say (renderFailure (FlagFailure e) ++ "\n" ++ usageText prog)
      failWith (FlagFailure e)
    Right opts -> case interpretOptions opts of
      Left e -> failWith (UsageFailure e)
      Right ShowHelp -> say (usageText prog) >> pure ExitSuccess
      Right ShowVersion -> putStr versionText >> hFlush stdout >> pure ExitSuccess
      Right (RunAction o) -> do
        env <- snapshotEnv
        case resolveStorePaths osFamily env of
          Left e -> failWith (LocationFailure e)
          Right paths -> case selectAction o of
            Left e -> failWith (UsageFailure e)
            Right action -> either failWith (const (pure ExitSuccess)) =<< perform paths action

snapshotEnv :: IO EnvSnapshot
snapshotEnv =
  EnvSnapshot
    <$> lookupEnv "SECRET_STORE_DIR"
    <*> lookupEnv "XDG_CONFIG_HOME"
    <*> lookupEnv "HOME"
    <*> lookupEnv "AppData"

type Result = Either Failure ()

perform :: StorePaths -> Action -> IO Result
perform paths = \case
  SaveSecret -> withAge paths saveFlow
  DeleteSecret -> readable paths $ \store -> deleteFlow store
  RenameSecret -> readable paths $ \store -> renameFlow store
  RevealWithPicker timeout -> readable paths $ \store -> pickerRevealFlow store timeout
  RevealExact rawName timeout -> readable paths $ \store -> exactRevealFlow store rawName timeout

withAge :: StorePaths -> (Store -> IO Result) -> IO Result
withAge paths act = do
  tools <- locateAgeTools
  case tools of
    Left _ -> pure (Left AgeMissing)
    Right t -> act (Store paths t)

-- | The baseline's read preparation: a store with at least one record
-- file comes before the identity and the tools that read it.
readable :: StorePaths -> (Store -> IO Result) -> IO Result
readable paths act = do
  listed <- listCiphertexts paths
  case listed of
    Left e -> pure (Left e)
    Right [] -> pure (Left NoSecretsYet)
    Right _ -> withAge paths act

(?>) :: IO (Either Failure a) -> (a -> IO (Either Failure b)) -> IO (Either Failure b)
step ?> next = step >>= either (pure . Left) next

infixl 1 ?>

-- * Reveal

exactRevealFlow :: Store -> B.ByteString -> Natural -> IO Result
exactRevealFlow store rawName timeout =
  loadIdentityForRead store ?> \identity ->
    pure (either (Left . NameFailure) Right (validateSecretName rawName)) ?> \name ->
      listCiphertexts (storePaths store) ?> \paths ->
        findFirstMatch store identity name paths ?> \case
          Nothing -> pure (Left (SecretNotFound rawName))
          Just payload -> copyToClipboard (payloadSecret payload) timeout

pickerRevealFlow :: Store -> Natural -> IO Result
pickerRevealFlow store timeout =
  selectRecord store "secret> " ?> \(identity, sel) ->
    readSelected store identity False sel ?> \payload ->
      copyToClipboard (payloadSecret payload) timeout

-- | Scan with warnings, sort by name and let the person choose.
selectRecord :: Store -> String -> IO (Either Failure (Identity, SelectedRecord))
selectRecord store prompt =
  loadIdentityForRead store ?> \identity ->
    locatePicker ?> \picker ->
      listCiphertexts (storePaths store) ?> \paths ->
        scanRecords store identity warnUnreadable paths ?> \scanned -> do
          let offered =
                sortOn
                  (storedNameBytes . selectedName)
                  [SelectedRecord (scannedPath s) n (scannedCiphertext s) | s <- scanned, Just n <- [scannedName s]]
          if null offered
            then pure (Left NoReadableSecrets)
            else
              pick picker prompt (map selectedName offered) ?> \index ->
                pure (Right (identity, offered !! index))
  where
    warnUnreadable path = rawArgument path >>= say . skippingWarning

copyToClipboard :: B.ByteString -> Natural -> IO Result
copyToClipboard secret timeout = do
  env <- observeClipboardEnv
  case chooseWriter env of
    Left e -> pure (Left e)
    Right backend ->
      writeWith env backend secret ?> \() -> do
        let reader = matchingReader backend (`elem` clipboardProgramNames env)
        case planCleaner timeout secret reader of
          NoCleaner -> pure (Right ())
          NoMatchingReader -> say (noMatchingReaderWarning (toolProgram (writerTool backend))) >> pure (Right ())
          ScheduleCleaner _ -> scheduleFor backend >> pure (Right ())
  where
    scheduleFor :: Backend -> IO ()
    scheduleFor backend = do
      exe <- try getExecutablePath
      case exe of
        Left (e :: IOError) -> say (clearNotScheduledWarning (show e))
        Right path -> do
          outcome <- scheduleClear noHooks path backend timeout secret
          case outcome of
            Armed -> say (clearScheduledNotice timeout)
            NotArmed why -> say (clearNotScheduledWarning why)
            Unconfirmed -> say (clearNotScheduledWarning "the cleaner did not confirm the schedule")

-- * Save

saveFlow :: Store -> IO Result
saveFlow store =
  prepareSave store ?> \identity ->
    promptName "Secret name: " ?> \name -> do
      env <- observeClipboardEnv
      pure (chooseReader env) ?> \(_, tool) ->
        readWith env tool ?> \contents ->
          if B.null contents
            then pure (Left ClipboardEmpty)
            else
              commitSave store identity name contents ?> \result -> do
                say (savedNotice (secretNameBytes name))
                let incomplete = saveIncompleteCleanup result
                if incomplete > 0 then say (incompleteCleanupWarning incomplete) else pure ()
                pure (Right ())

promptName :: String -> IO (Either Failure SecretName)
promptName prompt = do
  say prompt
  hFlush stderr
  line <- try (BC.hGetLine stdin)
  pure $ case line of
    Left (e :: IOError)
      | isEOFErrorLike e -> either (Left . NameFailure) Right (validateSecretName "")
      | otherwise -> Left (PromptReadFailed (show e))
    Right bytes -> either (Left . NameFailure) Right (validateSecretName (trimPromptLine bytes))
  where
    isEOFErrorLike = isEOFError

-- * Delete and rename

deleteFlow :: Store -> IO Result
deleteFlow store =
  selectRecord store "delete secret> " ?> \(_, sel) ->
    deleteRecord store sel ?> \() -> do
      say (deletedNotice (storedNameBytes (selectedName sel)))
      pure (Right ())

renameFlow :: Store -> IO Result
renameFlow store =
  selectRecord store "rename secret> " ?> \(_, sel) ->
    promptName "New secret name: " ?> \newName ->
      renameRecord store sel newName ?> \case
        WasAlreadyNamed -> say (alreadyNamedNotice (storedNameBytes (selectedName sel))) >> pure (Right ())
        Renamed -> do
          say (renamedNotice (storedNameBytes (selectedName sel)) (secretNameBytes newName))
          pure (Right ())
