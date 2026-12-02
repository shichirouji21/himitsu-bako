-- | Framing for the private parent-to-cleaner handoff over an anonymous
-- pipe. The frame carries no names and travels only through the pipe.
--
-- Handshake: the parent writes one frame; the worker answers 'readyByte'
-- once the complete frame is validated; the parent then writes
-- 'commitByte' and closes the pipe; the worker requires end of input after
-- the commit and answers 'armedByte'. The worker never clears without a
-- commit, so a canceled or truncated handoff is harmless.
module HimitsuBako.CleanerProtocol
  ( Frame (..)
  , FrameError (..)
  , encodeFrame
  , encodeHeader
  , headerLength
  , decodeHeader
  , segmentLength
  , segments
  , readyByte
  , commitByte
  , armedByte
  , frameMagic
  ) where

import Data.Bits (shiftL, shiftR, (.&.))
import Data.ByteString (ByteString)
import qualified Data.ByteString as B
import Data.Word (Word64, Word8)
import HimitsuBako.Backend (Backend, backendCode, backendFromCode)
import Numeric.Natural (Natural)

data Frame = Frame
  { frameBackend :: Backend
  , frameTimeoutSeconds :: Natural
  , frameValue :: ByteString
  }
  deriving stock (Eq)

instance Show Frame where
  show f = "Frame " ++ show (frameBackend f) ++ " " ++ show (frameTimeoutSeconds f) ++ " <" ++ show (B.length (frameValue f)) ++ " bytes>"

data FrameError
  = BadMagic
  | UnknownBackend
  | BadTimeout
  | BadLength
  deriving stock (Eq, Show)

frameMagic :: ByteString
frameMagic = "HBKCLR\NUL\SOH"

headerLength :: Int
headerLength = B.length frameMagic + 1 + 8 + 8

-- | The largest piece either side moves at once. The worker never
-- allocates a declared length: it collects the bytes actually received, at
-- most this many per read, so memory follows the data that arrived. Each
-- piece must make progress within the handoff timeout, so a large value
-- is limited by neither a size cap nor its total transfer time.
segmentLength :: Int
segmentLength = 64 * 1024

readyByte, commitByte, armedByte :: Word8
readyByte = 0x52
commitByte = 0x43
armedByte = 0x41

encodeFrame :: Frame -> ByteString
encodeFrame f = encodeHeader (frameBackend f) (frameTimeoutSeconds f) (B.length (frameValue f)) <> frameValue f

-- | The fixed header for a value of the given length.
encodeHeader :: Backend -> Natural -> Int -> ByteString
encodeHeader backend seconds len =
  B.concat
    [ frameMagic
    , B.singleton (backendCode backend)
    , word64 (fromIntegral seconds)
    , word64 (fromIntegral len)
    ]

-- | The value as consecutive pieces of at most 'segmentLength' bytes
-- (slices, not copies); none for an empty value.
segments :: ByteString -> [ByteString]
segments v
  | B.null v = []
  | otherwise = let (piece, rest) = B.splitAt segmentLength v in piece : segments rest

-- | Decode the fixed header; returns the backend, timeout and the number of
-- value bytes that must follow. Any nonzero length a value in memory can
-- have is accepted; only zero and lengths beyond 'Int' (which no producer
-- can encode) are refused.
decodeHeader :: ByteString -> Either FrameError (Backend, Natural, Int)
decodeHeader header
  | B.length header /= headerLength || B.take (B.length frameMagic) header /= frameMagic = Left BadMagic
  | otherwise = do
      let rest = B.drop (B.length frameMagic) header
      backend <- maybe (Left UnknownBackend) Right (backendFromCode (B.head rest))
      let timeout = readWord64 (B.take 8 (B.drop 1 rest))
          len = readWord64 (B.drop 9 rest)
      if timeout == 0 then Left BadTimeout else Right ()
      if len == 0 || len > fromIntegral (maxBound :: Int) then Left BadLength else Right ()
      pure (backend, fromIntegral timeout, fromIntegral len)

word64 :: Word64 -> ByteString
word64 w = B.pack [fromIntegral ((w `shiftR` (8 * i)) .&. 0xFF) | i <- [7, 6 .. 0]]

readWord64 :: ByteString -> Word64
readWord64 = B.foldl' (\acc b -> (acc `shiftL` 8) + fromIntegral b) 0
