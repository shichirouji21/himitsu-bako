-- | Bounded concurrent work whose results are consumed strictly in input
-- order.
--
-- Up to @width@ actions run at once, started in input order. The consumer
-- sees each result in input order and decides to continue or stop, so a
-- decision depends only on the results before it, exactly as in a
-- sequential loop: a later failure cannot change an earlier answer, and an
-- earlier failure is seen before any later result. At most @width@ results
-- are held at any time. When the consumer stops, throws, or the caller is
-- cancelled, every outstanding action is cancelled and waited for (each
-- action owns its own cleanup, such as reaping a child process) before
-- control returns.
module HimitsuBako.Ordered
  ( Step (..)
  , forOrdered
  ) where

import Control.Concurrent.Async (asyncWithUnmask, cancel, wait)
import Control.Exception (finally, mask_)
import Data.Foldable (traverse_)
import Data.IORef (atomicModifyIORef', newIORef, readIORef)
import Data.Sequence (ViewL (..), viewl, (|>))
import qualified Data.Sequence as Seq

data Step = Continue | Stop
  deriving stock (Eq, Show)

forOrdered :: Int -> (a -> IO b) -> [a] -> (b -> IO Step) -> IO ()
forOrdered width act inputs consume = do
  -- The window: started actions whose results are not yet consumed.
  window <- newIORef Seq.empty
  loop window inputs `finally` (readIORef window >>= traverse_ cancel)
  where
    limit = max 1 width

    loop window pending = do
      current <- readIORef window
      case pending of
        x : rest | Seq.length current < limit -> do
          start window x
          loop window rest
        _ -> case viewl current of
          EmptyL -> pure ()
          a :< _ -> do
            result <- wait a
            -- Consumed: drop it from the window before deciding.
            atomicModifyIORef' window (\w -> (Seq.drop 1 w, ()))
            step <- consume result
            case step of
              Stop -> pure ()
              Continue -> loop window pending
    -- Registered in the window before it can run unmasked, so the cleanup
    -- always sees it.
    start window x = mask_ $ do
      a <- asyncWithUnmask (\unmask -> unmask (act x))
      atomicModifyIORef' window (\w -> (w |> a, ()))
