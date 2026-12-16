-- Throwaway spikes for plan questions Q5 and Q7 (checkpoint cp-baseline).
-- Not product code. Run only through the harness (class S, process
-- accounting), on the Linux venue before the Mac (SAFE-10). It starts only
-- age, harness substitutes and its own executable, by absolute path.
--
--   hb-spike q5 STORE NAME          exact-name reveal: discovery with real age, bound 8
--   hb-spike q7 parent SUBST MS     ordinary child, exec failures, then the cleaner re-exec
--   hb-spike q7 cleaner SUBST MS    (the re-executed cleaner)
{-# LANGUAGE OverloadedStrings #-}
module Main (main) where

import Control.Concurrent (MVar, forkIO, newEmptyMVar, newMVar, putMVar, takeMVar, threadDelay, withMVar)
import Control.Concurrent.QSem (newQSem, signalQSem, waitQSem)
import Control.Exception (IOException, SomeException, bracket_, evaluate, try)
import Control.Monad (forM, unless, void, when)
import qualified Data.ByteString as B (ByteString, drop, getContents, hGetContents, hPut, isPrefixOf, isSuffixOf, length, null, readFile)
import qualified Data.ByteString.Char8 as BC (dropWhile, dropWhileEnd, head, pack, replicate, split, takeWhile)
import Data.List (isSuffixOf, sort)
import Data.Maybe (mapMaybe)
import Data.Time.Clock (diffUTCTime, getCurrentTime)
import Data.Time.Clock.POSIX (utcTimeToPOSIXSeconds)
import System.Directory (doesDirectoryExist, listDirectory)
import System.Environment (getArgs, getExecutablePath, lookupEnv)
import System.Exit (ExitCode (..), exitWith)
import System.FilePath (takeDirectory, (</>))
import System.IO (Handle, IOMode (WriteMode), hClose, hPutStrLn, openFile, stderr)
import System.Posix.Files (fileAccess)
import System.Posix.IO (FdOption (CloseOnExec), setFdOption)
import System.Posix.Types (Fd (..))
import System.Process

data Std = Inherit' | Pipe' | Null'

-- Spawn modes for Q5: the process library's close_fds (fork path), the plain
-- posix_spawn path, or posix_spawn after marking every descriptor above 2
-- close-on-exec, the pass and the start under one lock.
data Mode = CloseFds | NoCloseFds | CloexecPass | CloexecPassPipedWriter deriving (Eq)

data Spawner = Spawner Mode (MVar ())

newSpawner :: Mode -> IO Spawner
newSpawner m = Spawner m <$> newMVar ()

-- Every open descriptor above 2, from the OS's own listing, made close-on-exec.
cloexecAll :: IO ()
cloexecAll = do
  names <- listDirectory "/dev/fd"
  mapM_ mark names
  where
    mark n = case reads n of
      [(fd, "")] | fd > (2 :: Int) -> void (try (setFdOption (Fd (fromIntegral fd)) CloseOnExec True) :: IO (Either IOException ()))
      _ -> pure ()

-- R2: the one function that starts a process. Absolute path only, the
-- command's own environment, no shell.
spawn :: Spawner -> FilePath -> [String] -> (Std, Std, Std) -> Bool -> IO (Maybe Handle, Maybe Handle, Maybe Handle, ProcessHandle)
spawn (Spawner mode lock) exe args (i, o, e) session = do
  unless (take 1 exe == "/") $ ioError (userError ("not an absolute path: " ++ exe))
  let stream s = case s of
        Inherit' -> pure Inherit
        Pipe' -> pure CreatePipe
        Null' -> UseHandle <$> openFile "/dev/null" WriteMode
  si <- case i of Null' -> pure NoStream; _ -> stream i
  so <- stream o
  se <- stream e
  withMVar lock $ \_ -> do
    when (mode `elem` [CloexecPass, CloexecPassPipedWriter]) cloexecAll
    createProcess (proc exe args) {std_in = si, std_out = so, std_err = se, close_fds = mode == CloseFds,
                                   new_session = session, delegate_ctlc = False}

-- C13: the first executable non-directory hit along PATH; a hit through a
-- relative or empty entry makes the tool unavailable.
lookPath :: String -> IO (Maybe FilePath)
lookPath name = do
  path <- maybe "" id <$> lookupEnv "PATH"
  go (splitColon path)
  where
    go [] = pure Nothing
    go (d : ds) = do
      let cand = (if null d then "." else d) </> name
      isDir <- doesDirectoryExist cand
      ok <- if isDir then pure False else either (const False) id <$> (try (fileAccess cand False False True) :: IO (Either IOException Bool))
      if ok then pure (if take 1 d == "/" then Just cand else Nothing) else go ds
    splitColon s = case break (== ':') s of
      (a, []) -> [a]
      (a, _ : rest) -> a : splitColon rest

firstKeyLine :: B.ByteString -> Maybe B.ByteString
firstKeyLine = go . BC.split '\n'
  where
    go [] = Nothing
    go (l : ls) =
      let ws = " \t\r\n\v\f" :: String
          t = BC.dropWhile (`elem` ws) (BC.dropWhileEnd (`elem` ws) l)
       in if B.null t || BC.head t == '#' then go ls else Just t

data Outcome = Decrypted B.ByteString | Unreadable | ToolFailure String

decrypt :: Spawner -> FilePath -> B.ByteString -> FilePath -> IO Outcome
decrypt cf age key file = do
  (Just hin, Just hout, Just herr, ph) <- spawn cf age ["-d", "-i", "-", "--", file] (Pipe', Pipe', Pipe') False
  errVar <- newEmptyMVar
  _ <- forkIO (B.hGetContents herr >>= evaluate >>= putMVar errVar)
  _ <- try (B.hPut hin (key <> "\n") >> hClose hin) :: IO (Either IOException ())
  out <- B.hGetContents hout
  _ <- takeMVar errVar
  code <- waitForProcess ph
  pure $ case code of
    ExitSuccess -> Decrypted out
    ExitFailure 1 -> Unreadable
    ExitFailure n -> ToolFailure ("age exit " ++ show n)

q5 :: Mode -> FilePath -> String -> IO ()
q5 mode store name = do
  cf <- newSpawner mode
  t0 <- getCurrentTime
  age <- lookPath "age" >>= maybe (failWith "age not found") pure
  ident <- B.readFile (store </> "identity.txt")
  key <- case firstKeyLine ident of
    Just k | BC.pack "AGE-SECRET-KEY-1" `B.isPrefixOf` k -> pure k
    _ -> failWith "invalid identity"
  files <- map ((store </> "secrets") </>) . sort . filter (".age" `isSuffixOf`) <$> listDirectory (store </> "secrets")
  sem <- newQSem 8
  vars <- forM files $ \f -> do
    v <- newEmptyMVar
    _ <- forkIO $ do
      r <- try (bracket_ (waitQSem sem) (signalQSem sem) (decrypt cf age key f)) :: IO (Either SomeException Outcome)
      putMVar v (either (ToolFailure . show) id r)
    pure (f, v)
  outcomes <- forM vars $ \(f, v) -> (,) f <$> takeMVar v
  t1 <- getCurrentTime
  let failures = [m | (_, ToolFailure m) <- outcomes]
  unless (null failures) $ failWith ("tool failure: " ++ head failures)
  let names = mapMaybe (\(f, o) -> case o of Decrypted p -> Just (f, BC.takeWhile (/= '\n') p); _ -> Nothing) outcomes
  case [f | (f, n) <- names, n == BC.pack name] of
    [] -> do
      hPutStrLn stderr ("q5: " ++ show (length files) ++ " files, discovery " ++ ms t0 t1)
      hPutStrLn stderr ("Error: secret " ++ show name ++ " was not found")
      exitWith (ExitFailure 1)
    (f : _) -> do
      again <- decrypt cf age key f
      payload <- case again of Decrypted p -> pure p; _ -> failWith "re-decrypt failed"
      ta <- getCurrentTime
      writer <- lookPath "pbcopy" >>= maybe (failWith "no writer") pure
      let Spawner wmode _ = cf
          wio = if wmode == CloexecPassPipedWriter then (Pipe', Pipe', Pipe') else (Pipe', Inherit', Inherit')
      (Just hin, _, _, ph) <- spawn cf writer [] wio False
      tb <- getCurrentTime
      B.hPut hin (B.drop 1 (BC.dropWhile (/= '\n') payload))
      hClose hin
      tc <- getCurrentTime
      _ <- waitForProcess ph
      t2 <- getCurrentTime
      hPutStrLn stderr ("q5: " ++ show (length files) ++ " files, discovery " ++ ms t0 t1 ++ ", re-decrypt " ++ ms t1 ta
                        ++ ", writer start " ++ ms ta tb ++ ", writer input " ++ ms tb tc ++ ", writer wait " ++ ms tc t2
                        ++ ", total " ++ ms t0 t2 ++ "; writer spawned at " ++ show (realToFrac (utcTimeToPOSIXSeconds tb) :: Double))
  where
    ms a b = show (round (realToFrac (diffUTCTime b a) * 1000 :: Double) :: Int) ++ " ms"

q7parent :: FilePath -> String -> IO ()
q7parent subst delayMs = do
  sp <- newSpawner CloseFds
  -- An ordinary child, started the way R2 will start one.
  (Just hin, _, _, ph) <- spawn sp subst [] (Pipe', Inherit', Inherit') False
  B.hPut hin (BC.pack "ordinary")
  hClose hin
  _ <- waitForProcess ph
  -- Failed starts must be observable.
  r1 <- try (spawn sp (subst ++ ".missing") [] (Null', Null', Null') False) :: IO (Either IOException (Maybe Handle, Maybe Handle, Maybe Handle, ProcessHandle))
  hPutStrLn stderr ("q7: missing executable -> " ++ either show (const "STARTED") r1)
  r2 <- try (spawn sp (takeDirectory (takeDirectory subst) </> "config.json") [] (Null', Null', Null') False) :: IO (Either IOException (Maybe Handle, Maybe Handle, Maybe Handle, ProcessHandle))
  hPutStrLn stderr ("q7: non-executable file -> " ++ either show (const "STARTED") r2)
  -- The cleaner: this executable again, by the path the OS reports, in a new session.
  self <- getExecutablePath
  (Just h, _, _, _) <- spawn sp self ["q7", "cleaner", subst, delayMs] (Pipe', Null', Null') True
  let payload = BC.replicate 200000 'x' <> BC.pack "END"
  r <- try (B.hPut h payload >> hClose h) :: IO (Either IOException ())
  hPutStrLn stderr ("q7: handoff " ++ either show (const "complete") r ++ " (" ++ show (B.length payload) ++ " bytes)")

q7cleaner :: FilePath -> String -> IO ()
q7cleaner subst delayMs = do
  sp <- newSpawner CloseFds
  got <- B.getContents
  unless (B.length got == 200003 && BC.pack "END" `B.isSuffixOf` got) $ exitWith (ExitFailure 3)
  threadDelay (read delayMs * 1000)
  (Just hin, _, _, ph) <- spawn sp subst [] (Pipe', Inherit', Inherit') False
  hClose hin
  void (waitForProcess ph)

failWith :: String -> IO a
failWith m = hPutStrLn stderr ("Error: " ++ m) >> exitWith (ExitFailure 1)

main :: IO ()
main = do
  args <- getArgs
  case args of
    ["q5", store, name] -> q5 CloseFds store name
    ["q5nocf", store, name] -> q5 NoCloseFds store name
    ["q5cx", store, name] -> q5 CloexecPass store name
    ["q5cxp", store, name] -> q5 CloexecPassPipedWriter store name
    ["q7", "parent", subst, ms] -> q7parent subst ms
    ["q7", "cleaner", subst, ms] -> q7cleaner subst ms
    _ -> failWith "usage: hb-spike q5 STORE NAME | q7 parent SUBST MS"
