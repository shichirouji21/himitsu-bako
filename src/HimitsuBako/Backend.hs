-- | Clipboard backend selection (pure). The baseline's availability order
-- is kept; Wayland and X11 tools additionally require a matching session so
-- that an X11-only session with wl-clipboard installed uses X11. Reading and
-- writing are separate capabilities, and the cleaner reads through the
-- reader that matches the backend that wrote.
module HimitsuBako.Backend
  ( Backend (..)
  , Tool (..)
  , Session (..)
  , readerTool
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
  PowerShell ->
    Just
      ( Tool
          "powershell.exe"
          ["-NoProfile", "-Command", "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; Get-Clipboard -Raw"]
      )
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
