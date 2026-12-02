-- | Where to look for a tool (pure), following Go's @os/exec.LookPath@
-- (Go 1.19 and later): the candidates in search order, each marked
-- relative or not. The first existing executable candidate decides; if it
-- was reached through a relative or empty PATH entry (or, on Windows, the
-- implicit current directory) the tool is refused, as Go refuses it with
-- @ErrDot@, rather than run or searched for further.
module HimitsuBako.ToolPath
  ( Candidate (..)
  , searchCandidates
  , splitListWindows
  , nativeFamily
  ) where

import Data.Char (toLower)
import HimitsuBako.Location (OsFamily (..))
import qualified System.FilePath.Posix as Posix
import qualified System.FilePath.Windows as Win
import qualified System.Info

data Candidate = Candidate
  { candidatePath :: FilePath
  , candidateRelative :: Bool
  }
  deriving stock (Eq, Show)

nativeFamily :: OsFamily
nativeFamily = case System.Info.os of
  "mingw32" -> Windows
  "darwin" -> Darwin
  _ -> Linux

-- | Candidates for a bare tool name, from PATH, PATHEXT and whether
-- NoDefaultCurrentDirectoryInExePath is set (Windows only).
searchCandidates :: OsFamily -> Maybe String -> Maybe String -> Bool -> String -> [Candidate]
searchCandidates family path pathext noDefaultCwd name = case family of
  Windows ->
    let dirs = (if noDefaultCwd then [] else ["."]) ++ filter (not . null) (splitListWindows (maybe "" id path))
     in [Candidate c (not (Win.isAbsolute c)) | d <- dirs, c <- withExts (d Win.</> name)]
  _ ->
    -- An empty entry means the current directory; an empty PATH has no
    -- entries at all (Go's filepath.SplitList).
    let dirs = map (\d -> if null d then "." else d) (entries ':')
     in [Candidate c (not (Posix.isAbsolute c)) | d <- dirs, let c = d Posix.</> name]
  where
    entries sep = case path of
      Nothing -> []
      Just "" -> []
      Just p -> splitOn sep p
    exts = case filter (not . null) (splitOn ';' (maybe "" (map toLower) pathext)) of
      [] -> [".com", ".exe", ".bat", ".cmd"]
      es -> [if take 1 e == "." then e else '.' : e | e <- es]
    withExts base = (if Win.hasExtension name then [base] else []) ++ [base ++ e | e <- exts]

-- | Go's filepath.SplitList on Windows (path/filepath/path_windows.go):
-- split at semicolons outside double quotes, then remove the quotes, so
-- a quoted directory may contain spaces or semicolons.
splitListWindows :: String -> [String]
splitListWindows "" = []
splitListWindows p = map (filter (/= '"')) (go p False "")
  where
    go [] _ acc = [reverse acc]
    go (c : cs) quoted acc
      | c == '"' = go cs (not quoted) (c : acc)
      | c == ';' && not quoted = reverse acc : go cs quoted ""
      | otherwise = go cs quoted (c : acc)

splitOn :: Char -> String -> [String]
splitOn sep s = case break (== sep) s of
  (chunk, []) -> [chunk]
  (chunk, _ : rest) -> chunk : splitOn sep rest
