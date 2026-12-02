-- | Interactive selection through fzf. Only picker rows (index and name
-- label) are sent to fzf; the result is resolved to an offered position.
module HimitsuBako.Picker
  ( Picker
  , locatePicker
  , pick
  ) where

import HimitsuBako.Messages (Failure (..))
import HimitsuBako.Name (StoredName)
import HimitsuBako.Process
import HimitsuBako.Selection
import System.Exit (ExitCode (..))

newtype Picker = Picker FilePath

locatePicker :: IO (Either Failure Picker)
locatePicker = maybe (Left FzfMissing) (Right . Picker) <$> findProgram "fzf"

-- | Run fzf over the offered names and return the zero-based position of
-- the selected row. fzf draws on the terminal itself; its standard error
-- is the caller's, as in the baseline. There is no timeout: a person is
-- choosing.
pick :: Picker -> String -> [StoredName] -> IO (Either Failure Int)
pick (Picker program) prompt names = do
  r <-
    runTool
      (spec program (pickerArguments prompt))
        { specInput = FeedBytes (pickerInput names)
        , specErrors = InheritErrors
        , -- fzf may accept a choice before it has read every row; the
          -- selection is still resolved against the offered rows.
          specRequireInput = False
        }
  pure $ case r of
    Left _ -> Left NoSecretSelected
    Right res -> case resultExit res of
      ExitSuccess -> case resolveSelection names (resultOutput res) of
        Right index -> Right index
        Left _ -> Left InvalidSelection
      ExitFailure _ -> Left NoSecretSelected
