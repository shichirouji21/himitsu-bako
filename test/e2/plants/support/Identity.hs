-- A clean core module declaring the third secret seed (stand-in for the product's).
module HimitsuBako.Core.Identity (KeyLine, keyLineBytes) where

import Data.ByteString (ByteString)

newtype KeyLine = KeyLine ByteString

keyLineBytes :: KeyLine -> ByteString
keyLineBytes (KeyLine k) = k
