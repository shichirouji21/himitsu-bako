-- | Clipboard backend selection (pure). The baseline's availability order
-- is kept; Wayland and X11 tools additionally require a matching session so
-- that an X11-only session with wl-clipboard installed uses X11. Reading and
-- writing are separate capabilities, and the cleaner reads through the
-- reader that matches the backend that wrote.
module HimitsuBako.Backend
  ( Backend (..)
  , Tool (..)
  , Session (..)
  , WaylandAccess (..)
  , waylandAccess
  , waylandUsable
  , readerTool
  , powerShellReadScript
  , writerTool
  , selectReader
  , selectWriter
  , matchingReader
  , backendCode
  , backendFromCode
  , allBackends
  ) where

import Data.Word (Word8)

data Backend
  = MacPasteboard
  | WaylandClipboard
  | XClip
  | XSel
  | PowerShell
  | ClipExe
  deriving stock (Eq, Show, Enum, Bounded)

data Tool = Tool
  { toolProgram :: String
  , toolArgs :: [String]
  }
  deriving stock (Eq, Show)

-- | How a Wayland client started by this program could reach the
-- compositor. Children inherit only descriptors 0-2, so an inherited
-- connection named by WAYLAND_SOCKET cannot reach them.
data WaylandAccess
  = -- | A socket a new client can connect to by name: WAYLAND_DISPLAY, or
    -- the default "wayland-0" present in XDG_RUNTIME_DIR.
    WaylandNamed
  | -- | Only WAYLAND_SOCKET, an already-connected descriptor of the caller.
    WaylandDescriptorOnly
  | NoWayland
  deriving stock (Eq, Show)

-- | Classify from WAYLAND_DISPLAY, WAYLAND_SOCKET and whether the default
-- socket exists. A name (explicit or default) is preferred: it is the
-- connection the child can actually make.
waylandAccess :: Maybe String -> Maybe String -> Bool -> WaylandAccess
waylandAccess display socket defaultSocketExists
  | nonEmpty display = WaylandNamed
  | defaultSocketExists = WaylandNamed
  | nonEmpty socket = WaylandDescriptorOnly
  | otherwise = NoWayland
  where
    nonEmpty = maybe False (not . null)

-- | Whether Wayland tools are eligible. A session reachable only through
-- an inherited WAYLAND_SOCKET descriptor is not (Operator decision #100):
-- the tools would not receive it, so another backend is chosen before any
-- write, or none.
waylandUsable :: WaylandAccess -> Bool
waylandUsable = \case
  WaylandNamed -> True
  WaylandDescriptorOnly -> False
  NoWayland -> False

data Session = Session
  { sessionWayland :: Bool
  , sessionX11 :: Bool
  }
  deriving stock (Eq, Show)

allBackends :: [Backend]
allBackends = [minBound .. maxBound]

readerTool :: Backend -> Maybe Tool
readerTool = \case
  MacPasteboard -> Just (Tool "pbpaste" [])
  WaylandClipboard -> Just (Tool "wl-paste" ["--no-newline"])
  XClip -> Just (Tool "xclip" ["-selection", "clipboard", "-out"])
  XSel -> Just (Tool "xsel" ["--clipboard", "--output"])
  PowerShell -> Just (Tool "powershell.exe" ["-NoProfile", "-Command", powerShellReadScript])
  ClipExe -> Nothing

writerTool :: Backend -> Tool
writerTool = \case
  MacPasteboard -> Tool "pbcopy" []
  WaylandClipboard -> Tool "wl-copy" []
  XClip -> Tool "xclip" ["-selection", "clipboard", "-in"]
  XSel -> Tool "xsel" ["--clipboard", "--input"]
  PowerShell ->
    Tool
      "powershell.exe"
      [ "-NoProfile"
      , "-Command"
      , "[Console]::InputEncoding = [System.Text.Encoding]::UTF8; $text = [Console]::In.ReadToEnd(); Set-Clipboard -Value $text"
      ]
  ClipExe -> Tool "clip.exe" []

-- | The PowerShell reader writes exactly the clipboard text as UTF-8
-- (no byte order mark) to standard output. Printing the string as an
-- expression result, as Go 1.1.0 did, lets PowerShell's formatter append
-- a line ending, which changed saved values and kept an unchanged
-- clipboard from being cleared (approved difference, Operator #193).
-- Genuine trailing LF or CRLF is kept; nothing is trimmed. Any error
-- (including from Get-Clipboard) ends the script with a failure status.
powerShellReadScript :: String
powerShellReadScript =
  "$ErrorActionPreference = 'Stop'; "
    ++ "$t = Get-Clipboard -Raw; "
    ++ "if ($null -eq $t) { $t = '' }; "
    ++ "$b = [System.Text.UTF8Encoding]::new($false).GetBytes([string]$t); "
    ++ "$o = [Console]::OpenStandardOutput(); "
    ++ "$o.Write($b, 0, $b.Length); "
    ++ "$o.Flush()"

suitable :: Session -> Backend -> Bool
suitable session = \case
  WaylandClipboard -> sessionWayland session
  XClip -> sessionX11 session
  XSel -> sessionX11 session
  _ -> True

-- | First suitable backend whose reader program is available.
selectReader :: Session -> (String -> Bool) -> Maybe Backend
selectReader session available =
  firstMatch [b | b <- allBackends, suitable session b, Just t <- [readerTool b], available (toolProgram t)]

-- | First suitable backend whose writer program is available.
selectWriter :: Session -> (String -> Bool) -> Maybe Backend
selectWriter session available =
  firstMatch [b | b <- allBackends, suitable session b, available (toolProgram (writerTool b))]

-- | The reader belonging to the backend that wrote, if it is available.
matchingReader :: Backend -> (String -> Bool) -> Maybe Tool
matchingReader backend available = case readerTool backend of
  Just t | available (toolProgram t) -> Just t
  _ -> Nothing

firstMatch :: [a] -> Maybe a
firstMatch = \case
  (x : _) -> Just x
  [] -> Nothing

backendCode :: Backend -> Word8
backendCode = fromIntegral . fromEnum

backendFromCode :: Word8 -> Maybe Backend
backendFromCode w
  | fromIntegral w <= fromEnum (maxBound :: Backend) = Just (toEnum (fromIntegral w))
  | otherwise = Nothing
