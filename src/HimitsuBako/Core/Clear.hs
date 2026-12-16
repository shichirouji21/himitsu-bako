-- | The clipboard cleaner's pure rules (section 5.3): the handoff's wire
-- format (CL1), the clear decision (CL3) and the delay in chunks (D13).
module HimitsuBako.Core.Clear
  ( cleanerArgument
  , handoffHeader
  , parseHandoff
  , shouldClear
  , delayChunks
  , maxChunkMicros
  ) where

import Data.ByteString (ByteString)
import qualified Data.ByteString as B (all, break, drop, length, null, split)
import qualified Data.ByteString.Char8 as BC (pack, readInteger)

import HimitsuBako.Core.Secret (Secret, mkSecret, secretBytes, secretNull)

-- | The hidden entry: argv exactly this one argument. Go's flag package
-- rejects it as undefined, so no argv the baseline accepts selects it (C1).
cleanerArgument :: ByteString
cleanerArgument = BC.pack "--internal-clipboard-cleaner"

-- | "HBC1 <delay in milliseconds> <length>\n"; the secret's bytes follow, then
-- end of file. Milliseconds carry sub-second delays for the internal entry
-- and any --timeout exactly (D13).
handoffHeader :: Integer -> Int -> ByteString
handoffHeader delayMs len = BC.pack ("HBC1 " ++ show delayMs ++ " " ++ show len ++ "\n")

-- | The whole handoff as read to end of file: the delay and the secret, or
-- Nothing when the header does not parse or the bytes are not exactly the
-- announced length (an incomplete handoff, CL3).
parseHandoff :: ByteString -> Maybe (Integer, Secret)
parseHandoff input = do
  let (line, rest) = B.break (== 10) input
  if B.null rest then Nothing else Just ()
  case B.split 32 line of
    [magic, d, n] | magic == BC.pack "HBC1" -> do
      delay <- decimal d
      len <- decimal n
      let body = B.drop 1 rest
      if toInteger (B.length body) == len then Just (delay, mkSecret body) else Nothing
    _ -> Nothing
  where
    decimal t
      | B.null t || not (B.all (\w -> w >= 48 && w <= 57) t) = Nothing
      | otherwise = case BC.readInteger t of
          Just (v, r) | B.null r -> Just v
          _ -> Nothing

-- | CL3: clear only when the read succeeded (Just) and returned exactly the
-- complete, non-empty secret.
shouldClear :: Secret -> Maybe Secret -> Bool
shouldClear secret readBack = case readBack of
  Just got -> not (secretNull secret) && secretBytes got == secretBytes secret
  Nothing -> False

-- | The longest single wait: one hour, in microseconds (fits any Int of 64 bits).
maxChunkMicros :: Int
maxChunkMicros = 3600 * 1000 * 1000

-- | The delay in waits of at most an hour that add up to it exactly; never
-- shortened, whatever the size (D13).
delayChunks :: Integer -> [Int]
delayChunks delayMs = go (max 0 delayMs * 1000)
  where
    go us
      | us <= 0 = []
      | us > toInteger maxChunkMicros = maxChunkMicros : go (us - toInteger maxChunkMicros)
      | otherwise = [fromInteger us]
