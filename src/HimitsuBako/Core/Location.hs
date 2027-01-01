-- | Where the store is (C6), and Go's filepath.Clean and Join. Pure: the
-- environment and the platform are data.
module HimitsuBako.Core.Location
  ( Platform (..)
  , StoreLayout (..)
  , resolveStore
  , layout
  , cleanPath
  , joinPath
  , parseEnviron
  ) where

import Data.ByteString (ByteString)
import qualified Data.ByteString as B (drop, elemIndex, intercalate, isPrefixOf, null, split, take)
import Data.Maybe (mapMaybe)
import qualified Data.ByteString.Char8 as BC (pack)

data Platform = MacOS | Linux
  deriving (Eq, Show)

data StoreLayout = StoreLayout
  { storeDir :: ByteString  -- ^ as given (Go keeps SECRET_STORE_DIR uncleaned)
  , storeRoot :: ByteString  -- ^ cleaned: the directory that the names of the files below lead to
  , secretsDir :: ByteString
  , identityFile :: ByteString
  , protectedFile :: ByteString  -- ^ of meaning on macOS only
  , recipientFile :: ByteString
  }
  deriving (Eq, Show)

-- | SECRET_STORE_DIR when non-empty; otherwise os.UserConfigDir() joined
-- with "himitsu-bako". Left is the cause after "could not resolve user
-- config directory: ".
resolveStore :: Platform -> (ByteString -> Maybe ByteString) -> Either ByteString StoreLayout
resolveStore platform env = case nonEmpty (BC.pack "SECRET_STORE_DIR") of
  Just dir -> Right (layout dir)
  Nothing -> layout . (`joinPath` BC.pack "himitsu-bako") <$> configDir
  where
    nonEmpty k = case env k of
      Just v | not (B.null v) -> Just v
      _ -> Nothing
    configDir = case platform of
      MacOS -> case nonEmpty (BC.pack "HOME") of
        Nothing -> Left (BC.pack "$HOME is not defined")
        Just h -> Right (h <> BC.pack "/Library/Application Support")
      Linux -> case nonEmpty (BC.pack "XDG_CONFIG_HOME") of
        Just x
          | BC.pack "/" `B.isPrefixOf` x -> Right x
          | otherwise -> Left (BC.pack "path in $XDG_CONFIG_HOME is relative")
        Nothing -> case nonEmpty (BC.pack "HOME") of
          Nothing -> Left (BC.pack "neither $XDG_CONFIG_HOME nor $HOME are defined")
          Just h -> Right (h <> BC.pack "/.config")

layout :: ByteString -> StoreLayout
layout dir =
  StoreLayout
    { storeDir = dir
    , storeRoot = cleanPath dir
    , secretsDir = joinPath dir (BC.pack "secrets")
    , identityFile = joinPath dir (BC.pack "identity.txt")
    , protectedFile = joinPath dir (BC.pack "identity.enclave")
    , recipientFile = joinPath dir (BC.pack "recipient.txt")
    }

-- | filepath.Join of two elements: the non-empty ones joined by "/", cleaned.
joinPath :: ByteString -> ByteString -> ByteString
joinPath a b
  | B.null a && B.null b = mempty
  | B.null a = cleanPath b
  | B.null b = cleanPath a
  | otherwise = cleanPath (a <> BC.pack "/" <> b)

-- | filepath.Clean (Unix): lexical only.
cleanPath :: ByteString -> ByteString
cleanPath p
  | B.null p = BC.pack "."
  | otherwise =
      let rooted = BC.pack "/" `B.isPrefixOf` p
          parts = filter (\x -> not (B.null x) && x /= BC.pack ".") (B.split 47 p)
          go acc [] = reverse acc
          go acc (x : xs)
            | x == BC.pack ".." = case acc of
                (y : ys) | y /= BC.pack ".." -> go ys xs
                _ | rooted -> go acc xs
                _ -> go (x : acc) xs
            | otherwise = go (x : acc) xs
          body = B.intercalate (BC.pack "/") (go [] parts)
       in if rooted
            then BC.pack "/" <> body
            else if B.null body then BC.pack "." else body

-- | The process environment as Go's syscall package reads it: an entry
-- without '=' is skipped, and the first of several entries with one name is
-- the one looked up. (unix's getEnvironment fails on an entry without '=',
-- so the raw entries are parsed here.)
parseEnviron :: [ByteString] -> [(ByteString, ByteString)]
parseEnviron = mapMaybe entry
  where
    entry e = (\i -> (B.take i e, B.drop (i + 1) e)) <$> B.elemIndex 61 e
