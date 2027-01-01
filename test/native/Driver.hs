-- | The program with a test entry in front, for the native part on a real Mac.
-- It takes the place of app/Main.hs in a test build and is never part of the
-- product: test/native/README.md says how it is built and run.
--
--   himitsu-bako native-test check DIR              nobody is asked; status 3 where no Enclave makes a key
--   himitsu-bako native-test make FILE              seals the synthetic line below into FILE
--   himitsu-bako native-test open FILE TEXT         one question of macOS, with TEXT
--   himitsu-bako native-test open-silent FILE TEXT  the same where macOS may not ask
--   himitsu-bako native-test damage FILE NEW        FILE with the last byte of its sealed part changed
--
-- With any other arguments it is the product. The calls, the handlers of the
-- signals and the command's end are the product's own.
module Main (main) where

import Control.Exception (SomeException, try)
import Control.Monad (forM, unless)
import Data.Bits (shiftR, xor, (.&.))
import Data.ByteString (ByteString)
import qualified Data.ByteString as B
import qualified Data.ByteString.Char8 as BC
import Data.Either (isRight)
import GHC.Clock (getMonotonicTime)
import System.Environment (getArgs)
import System.Exit (ExitCode (..))
import System.IO (BufferMode (NoBuffering), hFlush, hSetBuffering, stdout)
import System.Posix.IO (OpenMode (ReadOnly), closeFd, defaultFileFlags, openFd)
import Text.Printf (printf)

import qualified HimitsuBako.App as App
import HimitsuBako.Core.Enclave
import HimitsuBako.Shell.Enclave
import HimitsuBako.Shell.Files (removeTemp)
import HimitsuBako.Shell.Process (newSpawner)
import HimitsuBako.Shell.Signals (Lifecycle, finish, guardTemp, installHandlers, newLifecycle)

-- | Two test builds that differ in this letter are two executables to macOS.
variant :: Char
variant = 'A'

-- | Of the form and length of a key line, and no key.
synthetic :: ByteString
synthetic = BC.pack ("AGE-SECRET-KEY-1" ++ replicate 58 'Q')

main :: IO ()
main = do
  args <- getArgs
  case args of
    "native-test" : command -> do
      sp <- newSpawner
      life <- newLifecycle sp removeTemp
      installHandlers life
      hSetBuffering stdout NoBuffering
      r <- try (run life command) :: IO (Either SomeException ExitCode)
      code <- either (\e -> ExitFailure 1 <$ putStrLn ("FAIL " ++ show e)) pure r
      hFlush stdout
      finish life (pure ()) code
    _ -> App.main

run :: Lifecycle -> [String] -> IO ExitCode
run _ ["check", dir] = check dir
run _ ["make", file] = do
  r <- seal synthetic
  case r of
    Left e -> ExitFailure 3 <$ putStrLn ("no key: " ++ described e)
    Right s -> do
      B.writeFile file (toFile s)
      printf "build %c made a key of %d bytes, %d sealed bytes\n" variant (B.length (enclaveKey s)) (B.length (sealedBytes s))
      pure ExitSuccess
run life ["open", file, text] = open life MayAsk file text
run life ["open-silent", file, text] = open life MustNotAsk file text
run _ ["damage", file, new] = do
  s <- fromFile <$> B.readFile file
  B.writeFile new (toFile s {sealedBytes = changed (B.length (sealedBytes s) - 1) (sealedBytes s)})
  pure ExitSuccess
run _ _ = ExitFailure 2 <$ putStrLn "native-test: check DIR | make FILE | open FILE TEXT | open-silent FILE TEXT | damage FILE NEW"

-- | One unseal, with a registered temporary file beside it: a signal during
-- the question must leave neither the process nor that file.
open :: Lifecycle -> Interaction -> FilePath -> String -> IO ExitCode
open life interaction file text = do
  s <- fromFile <$> B.readFile file
  _ <- guardTemp life (BC.pack (file ++ ".temporary")) (Right <$> B.writeFile (file ++ ".temporary") B.empty) :: IO (Either () ())
  start <- getMonotonicTime
  r <- unseal interaction (BC.pack text) s
  end <- getMonotonicTime
  let seconds = end - start
  case r of
    Right plain | plain == synthetic -> ExitSuccess <$ printf "build %c: OPENED after %.1f s\n" variant seconds
    Right _ -> ExitFailure 1 <$ printf "build %c: OTHER BYTES after %.1f s\n" variant seconds
    Left e -> ExitFailure 4 <$ printf "build %c: REFUSED after %.1f s: %s\n" variant seconds (described e)

described :: Refusal -> String
described e = printf "%s, %s %d" (show (refusedStep e)) (if B.null (errorDomain e) then "no domain" else BC.unpack (errorDomain e)) (errorCode e)

-- ---------------------------------------------------------------- unattended

-- | What can be shown while macOS may not ask.
check :: FilePath -> IO ExitCode
check dir = do
  made <- seal synthetic
  case made of
    Left e -> ExitFailure 3 <$ putStrLn ("no Enclave key can be made here: " ++ described e)
    Right s -> do
      again <- seal synthetic
      let key = enclaveKey s
          silent = unseal MustNotAsk (BC.pack "no question is expected")
          with k = s {enclaveKey = k}
          authorization = "com.apple.LocalAuthentication"
      refusedSealed <- silent s
      refusedTwice <- silent s
      refusedDamagedBytes <- silent s {sealedBytes = changed 70 (sealedBytes s)}
      byDamage <- forM [0, 20, B.length key `div` 2, B.length key - 3] $ \at -> do
        r <- silent (with (changed at key))
        putStrLn ("     key byte " ++ show at ++ " changed: " ++ either described (const "OPENED") r)
        pure r
      byCut <- forM [0, 1, 100, B.length key - 1] $ \n -> do
        r <- silent (with (B.take n key))
        putStrLn ("     key cut to " ++ show n ++ " bytes: " ++ either described (const "OPENED") r)
        pure r
      tooLong <- seal (B.replicate 5000 65)
      B.writeFile (dir ++ "/flushed") (BC.pack "x")
      flushed <- forM [dir ++ "/flushed", dir] $ \path -> do
        fd <- openFd path ReadOnly defaultFileFlags
        syncFully fd <* closeFd fd
      notOpen <- syncFully 999
      let refusedBy domain code r = case r of
            Left e -> errorDomain e == BC.pack domain && code (errorCode e)
            Right _ -> False
          notByAuthorization r = case r of
            Left e -> errorDomain e /= BC.pack authorization
            Right _ -> False
      results <- forM
        [ ("the sealed bytes do not hold the line", not (synthetic `B.isInfixOf` toFile s))
        , ("a second seal has another key and other bytes", either (const False) (\t -> enclaveKey t /= key && sealedBytes t /= sealedBytes s) again)
        , ("without a question macOS refuses, by LocalAuthentication -1004", all (refusedBy authorization (== -1004)) [refusedSealed, refusedTwice])
        , ("damage of the sealed bytes does not show before the question", refusedBy authorization (== -1004) refusedDamagedBytes)
        , ("a damaged key is refused, and not by LocalAuthentication", all notByAuthorization byDamage)
        , ("a cut key is refused, and not by LocalAuthentication", all notByAuthorization byCut)
        , ("a line that does not fit is refused", either ((== TooLarge) . refusedStep) (const False) tooLong)
        , ("a file and a directory are flushed", all isRight flushed)
        , ("a descriptor that is not open is an error", either (/= 0) (const False) notOpen)
        ]
        (\(what, ok) -> ok <$ putStrLn ((if ok then "ok   " else "FAIL ") ++ what))
      unless (and results) $ putStrLn ("     as refused: " ++ either described (const "OPENED") refusedSealed)
      printf "native-test check, build %c: %d checks, %d failed; key %d bytes, sealed %d bytes\n" variant (length results) (length (filter not results)) (B.length key) (B.length (sealedBytes s))
      pure (if and results then ExitSuccess else ExitFailure 1)

changed :: Int -> ByteString -> ByteString
changed at b = B.take at b <> B.map (`xor` 1) (B.take 1 (B.drop at b)) <> B.drop (at + 1) b

-- | The key's length in two bytes, the key, the sealed bytes.
toFile :: Sealed -> ByteString
toFile (Sealed k s) = B.pack [fromIntegral (B.length k `shiftR` 8), fromIntegral (B.length k .&. 255)] <> k <> s

fromFile :: ByteString -> Sealed
fromFile b = Sealed (B.take n (B.drop 2 b)) (B.drop (2 + n) b)
  where
    n = fromIntegral (B.index b 0) * 256 + fromIntegral (B.index b 1)
