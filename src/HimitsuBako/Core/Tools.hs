-- | Which tool runs (C13, C10, D3, D15). Pure: what the file system says is
-- passed in as data by the shell.
module HimitsuBako.Core.Tools
  ( Probe (..)
  , Candidate (..)
  , pathCandidates
  , firstHit
  , Clip (..)
  , Role (..)
  , Session (..)
  , Backend (..)
  , chooseBackend
  , RuntimeDir (..)
  , d15Tmpdir
  , fzfArgs
  ) where

import Data.ByteString (ByteString)
import qualified Data.ByteString as B (isPrefixOf, null, split)
import qualified Data.ByteString.Char8 as BC (pack)

import HimitsuBako.Core.Location (joinPath)

data Probe = Executable | NotExecutable | Directory | Absent
  deriving (Eq, Show)

-- | A place along PATH where a tool may be: the cleaned path and whether it
-- came from a relative (or empty) entry.
data Candidate = Candidate
  { candidatePath :: ByteString
  , candidateRelative :: Bool
  }
  deriving (Eq, Show)

-- | Go's LookPath candidates: PATH entries in order, "" meaning ".". An unset
-- or empty PATH has none.
pathCandidates :: Maybe ByteString -> ByteString -> [Candidate]
pathCandidates path name = case path of
  Nothing -> []
  Just p
    | B.null p -> []
    | otherwise -> map cand (B.split 58 p)
  where
    cand dir =
      let d = if B.null dir then BC.pack "." else dir
       in Candidate (joinPath d name) (not (BC.pack "/" `B.isPrefixOf` d))

-- | The first executable, non-directory hit decides; a hit through a
-- relative entry makes the tool unavailable.
firstHit :: [(Candidate, Probe)] -> Maybe ByteString
firstHit probes = case [c | (c, Executable) <- probes] of
  (c : _) | not (candidateRelative c) -> Just (candidatePath c)
  _ -> Nothing

data Clip = Pb | Wl | Xclip | Xsel
  deriving (Eq, Show)

data Role = Reader | Writer
  deriving (Eq, Show)

-- | The session facts D3 looks at.
data Session = Session
  { waylandDisplay :: Bool  -- ^ WAYLAND_DISPLAY set and non-empty
  , display :: Bool  -- ^ DISPLAY set and non-empty
  , wayland0 :: Bool  -- ^ a socket wayland-0 in XDG_RUNTIME_DIR
  }
  deriving (Eq, Show)

data Backend = Backend
  { backendTool :: Clip
  , backendName :: ByteString  -- ^ the executable's name, looked up per C13
  , backendArgs :: [ByteString]
  }
  deriving (Eq, Show)

toolName :: Role -> Clip -> ByteString
toolName role c = BC.pack $ case (role, c) of
  (Reader, Pb) -> "pbpaste"
  (Writer, Pb) -> "pbcopy"
  (Reader, Wl) -> "wl-paste"
  (Writer, Wl) -> "wl-copy"
  (_, Xclip) -> "xclip"
  (_, Xsel) -> "xsel"

toolArgs :: Role -> Clip -> [ByteString]
toolArgs role c = map BC.pack $ case (role, c) of
  (_, Pb) -> []
  (Reader, Wl) -> ["--no-newline"]
  (Writer, Wl) -> []
  (Reader, Xclip) -> ["-selection", "clipboard", "-out"]
  (Writer, Xclip) -> ["-selection", "clipboard", "-in"]
  (Reader, Xsel) -> ["--clipboard", "--output"]
  (Writer, Xsel) -> ["--clipboard", "--input"]

-- | The baseline's order (pb, wl, xclip, xsel), except D3's one state: the
-- wl-clipboard tool and an X11 tool are both available, WAYLAND_DISPLAY is
-- unset or empty, DISPLAY is set, and no wayland-0 socket exists; then the
-- X11 tool (xclip, else xsel). `available` says whether a tool name
-- resolves per C13.
chooseBackend :: Role -> (ByteString -> Bool) -> Session -> Maybe Backend
chooseBackend role available sess = mk <$> pick
  where
    has c = available (toolName role c)
    x11 = if has Xclip then Just Xclip else if has Xsel then Just Xsel else Nothing
    d3 = has Wl && x11 /= Nothing && not (waylandDisplay sess) && display sess && not (wayland0 sess)
    pick
      | has Pb = Just Pb
      | d3 = x11
      | has Wl = Just Wl
      | otherwise = x11
    mk c = Backend c (toolName role c) (toolArgs role c)

-- | What the shell learned about XDG_RUNTIME_DIR.
data RuntimeDir = RuntimeDir
  { runtimePath :: ByteString
  , runtimeIsDir :: Bool
  , runtimeOwned :: Bool  -- ^ owned by the user running the command
  , runtimeWritable :: Bool
  }
  deriving (Eq, Show)

-- | D15: the TMPDIR to give wl-copy when it receives a non-empty secret from
-- the reveal (never the cleaner's clear): the runtime directory, when it is
-- an absolute path to a directory the user owns and can write.
d15Tmpdir :: Clip -> Role -> Bool -> Maybe RuntimeDir -> Maybe ByteString
d15Tmpdir Wl Writer True (Just r)
  | BC.pack "/" `B.isPrefixOf` runtimePath r && runtimeIsDir r && runtimeOwned r && runtimeWritable r =
      Just (runtimePath r)
d15Tmpdir _ _ _ _ = Nothing

-- | fzf's arguments (C9).
fzfArgs :: ByteString -> [ByteString]
fzfArgs prompt = [BC.pack "--delimiter=\t", BC.pack "--with-nth=1", BC.pack "--no-multi", BC.pack "--prompt=" <> prompt]
