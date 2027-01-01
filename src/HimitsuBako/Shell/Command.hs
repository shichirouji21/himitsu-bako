-- | What every command is made of: IO that can fail with a typed error, and
-- what a command carries with it.
module HimitsuBako.Shell.Command
  ( App (..)
  , io
  , failWith
  , orFail
  , catchApp
  , Ctx (..)
  , say
  , guard
  , needAge
  , needKeygen
  , discover
  , discoveryBound
  ) where

import Data.ByteString (ByteString)
import System.IO (stderr)

import HimitsuBako.Core.Error (AppError (..))
import HimitsuBako.Core.Identity (KeyLine)
import HimitsuBako.Core.Records (Discovery, discovery)
import HimitsuBako.Shell.Age (Age, AgeKeygen, decryptAll, findAge, findKeygen)
import HimitsuBako.Shell.Files (Guard)
import HimitsuBako.Shell.Process (Spawner)
import HimitsuBako.Shell.Signals (Lifecycle, emit, guardTemp, releaseTemp)

-- | IO that can fail with an AppError.
newtype App a = App {runApp :: IO (Either AppError a)}

instance Functor App where
  fmap f (App m) = App (fmap (fmap f) m)

instance Applicative App where
  pure = App . pure . Right
  App f <*> App x = App $ do
    a <- f
    case a of
      Left e -> pure (Left e)
      Right g -> fmap g <$> x

instance Monad App where
  App m >>= k = App $ do
    a <- m
    case a of
      Left e -> pure (Left e)
      Right x -> runApp (k x)

io :: IO a -> App a
io = App . fmap Right

failWith :: AppError -> App a
failWith = App . pure . Left

orFail :: IO (Either e a) -> (e -> AppError) -> App a
orFail m f = App (either (Left . f) Right <$> m)

catchApp :: App a -> (AppError -> App a) -> App a
catchApp (App m) h = App $ m >>= either (runApp . h) (pure . Right)

data Ctx = Ctx
  { cSpawner :: Spawner
  , cLife :: Lifecycle
  , cEnv :: ByteString -> Maybe ByteString
  }

say :: Ctx -> ByteString -> App ()
say ctx t = io (emit (cLife ctx) stderr t)

guard :: Ctx -> Guard
guard ctx = (guardTemp (cLife ctx), releaseTemp (cLife ctx))

-- | D9: a command fails with D9's message only for
-- a tool it runs; each is looked up where the command first needs it.
needAge :: Ctx -> App Age
needAge ctx = io (findAge (cEnv ctx)) >>= maybe (failWith AgeMissing) pure

needKeygen :: Ctx -> App AgeKeygen
needKeygen ctx = io (findKeygen (cEnv ctx)) >>= maybe (failWith AgeMissing) pure

-- | Discovery runs at most this many age processes at once (A6).
discoveryBound :: Int
discoveryBound = 8

-- | Every record decrypted (A5, A6); a tool failure ends the command.
discover :: Ctx -> Age -> KeyLine -> [ByteString] -> App Discovery
discover ctx age key paths = do
  outs <- io (decryptAll discoveryBound (cSpawner ctx) age key paths)
  either (failWith . AgeFailed) pure (discovery outs)
