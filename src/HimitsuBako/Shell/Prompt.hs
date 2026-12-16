-- | The name prompt: the text on stderr without a newline, one line from
-- stdin. End of input reads as an empty line.
module HimitsuBako.Shell.Prompt
  ( prompt
  ) where

import Control.Exception (IOException, try)
import Data.ByteString (ByteString)
import qualified Data.ByteString.Char8 as BC8 (hGetLine)
import qualified Data.ByteString.Char8 as BC (pack)
import System.IO (stdin)
import System.IO.Error (isEOFError)

import HimitsuBako.Core.Error (ioCause)

-- | `say` writes the prompt (the command's own output channel). Right the
-- line (its LF removed), Left the cause after "failed to read secret name: ".
prompt :: (ByteString -> IO ()) -> ByteString -> IO (Either ByteString ByteString)
prompt say text = do
  say text
  r <- try (BC8.hGetLine stdin)
  pure $ case r of
    Right l -> Right l
    Left e
      | isEOFError e -> Right mempty
      | otherwise -> Left (BC.pack "read /dev/stdin: " <> ioCause (show (e :: IOException)))
