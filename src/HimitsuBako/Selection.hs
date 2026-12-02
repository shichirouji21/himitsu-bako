-- | Picker framing (pure). Each offered record is one fzf row,
-- @index TAB label@, where the label is the stored name with tab and CR made
-- visible so it stays on one row, and every backslash doubled so that a
-- name containing a tab and one containing a literal backslash-t (or CR
-- and backslash-r) are shown differently: distinct names have distinct
-- labels. The selection is resolved through the index and the exact
-- offered row, never through the label or the path.
module HimitsuBako.Selection
  ( pickerLabel
  , pickerInput
  , pickerArguments
  , SelectionError (..)
  , resolveSelection
  ) where

import Data.ByteString (ByteString)
import qualified Data.ByteString as B
import qualified Data.ByteString.Char8 as BC
import HimitsuBako.Name (StoredName, storedNameBytes)

pickerLabel :: StoredName -> ByteString
pickerLabel = BC.concatMap escape . storedNameBytes
  where
    escape '\t' = "\\t"
    escape '\r' = "\\r"
    escape '\\' = "\\\\"
    escape c = BC.singleton c

row :: Int -> StoredName -> ByteString
row index name = BC.pack (show index) <> "\t" <> pickerLabel name

pickerInput :: [StoredName] -> ByteString
pickerInput names = B.concat [row i n <> "\n" | (i, n) <- zip [1 ..] names]

pickerArguments :: String -> [String]
pickerArguments prompt = ["--delimiter=\t", "--with-nth=2..", "--no-multi", "--prompt=" ++ prompt]

data SelectionError
  = EmptySelection
  | UnrecognizedSelection
  deriving stock (Eq, Show)

-- | Resolve picker output to the zero-based offered position. The output
-- must be exactly one offered row (optionally followed by line endings).
resolveSelection :: [StoredName] -> ByteString -> Either SelectionError Int
resolveSelection names output =
  let line = BC.dropWhileEnd (\c -> c == '\r' || c == '\n') output
      (indexText, rest) = BC.break (== '\t') line
   in if B.null line
        then Left EmptySelection
        else case BC.readInt indexText of
          Just (index, "")
            | index >= 1
            , index <= length names
            , not (B.null rest)
            , line == row index (names !! (index - 1)) ->
                Right (index - 1)
          _ -> Left UnrecognizedSelection
