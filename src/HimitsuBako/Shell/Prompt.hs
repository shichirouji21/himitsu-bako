-- | The name prompt: the text on stderr without a newline, one line from
-- stdin. End of input reads as an empty line.
module HimitsuBako.Shell.Prompt
  ( prompt
  ) where

import Control.Exception (IOException, try)
import Data.ByteString (ByteString)
import qualified Data.ByteString as B (hPut)
import qualified Data.ByteString.Char8 as BC8 (hGetLine)
import qualified Data.ByteString.Char8 as BC (pack)
import Data.Char (toLower)
import System.IO (hFlush, stderr, stdin)
import System.IO.Error (ioeGetErrorType, isEOFError)

-- | Right the line (its LF removed), Left the cause after "failed to read
-- secret name: ".
prompt :: ByteString -> IO (Either ByteString ByteString)
prompt text = do
  B.hPut stderr text
  hFlush stderr
  r <- try (BC8.hGetLine stdin)
  pure $ case r of
    Right l -> Right l
    Left e
      | isEOFError e -> Right mempty
      | otherwise -> Left (BC.pack "read /dev/stdin: " <> BC.pack (lowerFirst (description e)))
  where
    lowerFirst (c : cs) = toLower c : cs
    lowerFirst [] = []
    description :: IOException -> String
    description e =
      let s = show e
       in case break (== '(') (reverse s) of
            (_, []) -> show (ioeGetErrorType e)
            (r, _ : _) -> takeWhile (/= ')') (reverse r)
