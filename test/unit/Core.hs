-- | Unit and property tests for the pure core. Expected values come from
-- the Go 1.1.0 baseline's rules (flag, strconv, filepath, os) or from the
-- approved contract, not from the code under test.
module Core (coreTests) where

import qualified Data.ByteString as B
import qualified Data.ByteString.Char8 as BC
import Data.Bits (shiftR)
import Data.List (nub)
import Data.Word (Word64)
import HimitsuBako.AgeFailure
import HimitsuBako.Backend
import HimitsuBako.CleanerPolicy
import HimitsuBako.CleanerProtocol
import HimitsuBako.Cli
import HimitsuBako.GoText
import HimitsuBako.Identity
import HimitsuBako.Isolation
import HimitsuBako.Location
import HimitsuBako.Name
import HimitsuBako.Payload
import HimitsuBako.Plan
import HimitsuBako.Selection
import HimitsuBako.ToolPath
import System.Exit (ExitCode (..))
import Fixtures
import Test.QuickCheck
import Test.Tasty
import Test.Tasty.HUnit
import Test.Tasty.QuickCheck (testProperty)

coreTests :: TestTree
coreTests =
  testGroup
    "pure core"
    [ goTextTests
    , nameTests
    , payloadTests
    , identityTests
    , locationTests
    , cliTests
    , backendTests
    , cleanerPolicyTests
    , protocolTests
    , ageFailureTests
    , selectionTests
    , toolPathTests
    , planTests
    , isolationTests
    ]

goTextTests :: TestTree
goTextTests =
  testGroup
    "Go text rules"
    [ testCase "quote ASCII, quotes and backslash" $ goQuote "a \"b\" \\c" @?= "\"a \\\"b\\\" \\\\c\""
    , testCase "quote control characters" $ goQuote "\t\n\r\SOH\DEL" @?= "\"\\t\\n\\r\\x01\\x7f\""
    , testCase "quote keeps printable Unicode" $ goQuote "caf\xc3\xa9" @?= "\"caf\233\""
    , testCase "quote escapes invalid UTF-8 bytewise" $ goQuote "\xff\xc3" @?= "\"\\xff\\xc3\""
    , testCase "quote escapes non-ASCII spaces" $ goQuote "\xc2\xa0" @?= "\"\\u00a0\""
    , testCase "quote escapes a lone surrogate encoding" $ goQuote "\xed\xa0\x80" @?= "\"\\xed\\xa0\\x80\""
    , testCase "trim ASCII and Unicode space" $ goTrimSpace " \t\xc2\xa0key\r\n\xe3\x80\x80" @?= "key"
    , testCase "trim keeps inner space" $ goTrimSpace "  a b  " @?= "a b"
    , testCase "clean empty" $ goCleanPosix "" @?= "."
    , testCase "clean duplicate slashes and dots" $ goCleanPosix "a//b/./c/" @?= "a/b/c"
    , testCase "clean dot-dot" $ goCleanPosix "a/b/../c" @?= "a/c"
    , testCase "clean leading dot-dot kept" $ goCleanPosix "../../a" @?= "../../a"
    , testCase "clean rooted dot-dot" $ goCleanPosix "/../a" @?= "/a"
    , testCase "clean root" $ goCleanPosix "/" @?= "/"
    , testCase "clean windows drive" $ goCleanWindows "C:/Users/x/../y\\AppData" @?= "C:\\Users\\y\\AppData"
    , -- Expected values from Go 1.26 path/filepath on Windows (the
      -- baseline's toolchain): Clean("C:") is "C:.", and Clean prefixes
      -- ".\\" or "\\." when cleaning exposes a colon element or "\\??".
      testCase "clean windows volumes (Go 1.26)" $
        mapM_
          (\(i, o') -> (i, goCleanWindows i) @?= (i, o'))
          [ ("C:", "C:.")
          , ("C:x\\..", "C:.")
          , ("C:.", "C:.")
          , ("C:\\", "C:\\")
          , ("c:/x/..", "c:\\")
          , ("1:", "1:.")
          , ("", ".")
          , ("\\\\host\\share", "\\\\host\\share")
          , ("\\\\host\\share\\x\\..", "\\\\host\\share\\")
          , ("\\\\.\\UNC\\host\\share\\x\\..", "\\\\.\\UNC\\host\\share\\")
          , ("x\\..\\c:foo", ".\\c:foo")
          , ("ab:c", "ab:c")
          , ("ab:c\\", "ab:c")
          , ("\\a\\..\\??\\c:\\x", "\\.\\??\\c:\\x")
          ]
    , testCase "join windows (Go 1.26)" $
        mapM_
          (\(es, o') -> (es, goJoinWindows es) @?= (es, o'))
          [ (["C:", "f"], "C:f")
          , (["C:", "\\f"], "C:\\f")
          , (["C:\\", "f"], "C:\\f")
          , (["C:.", "f"], "C:f")
          , (["a", "b"], "a\\b")
          , (["", "b"], "b")
          , (["\\", "??"], "\\.\\??")
          ]
    ]

nameTests :: TestTree
nameTests =
  testGroup
    "names"
    [ testCase "empty rejected" $ validateSecretName "" @?= Left EmptyName
    , testCase "tab rejected" $ validateSecretName "a\tb" @?= Left NameHasTabOrNewline
    , testCase "CR rejected" $ validateSecretName "a\rb" @?= Left NameHasTabOrNewline
    , testCase "LF rejected" $ validateSecretName "a\nb" @?= Left NameHasTabOrNewline
    , testCase "spaces and Unicode significant" $
        fmap secretNameBytes (validateSecretName " caf\xc3\xa9 ") @?= Right " caf\xc3\xa9 "
    , testCase "non-UTF-8 bytes accepted" $ fmap secretNameBytes (validateSecretName "\xff\x00") @?= Right "\xff\x00"
    , testCase "prompt trims every trailing CR and LF" $ trimPromptLine "name\r\r\n" @?= "name"
    , testCase "prompt keeps inner CR" $ trimPromptLine "a\rb\n" @?= "a\rb"
    , testProperty "validation accepts exactly nonempty names without tab/CR/LF" $
        \(Bytes raw) ->
          let ok = not (B.null raw) && not (BC.any (`elem` ("\t\r\n" :: String)) raw)
           in either (const False) (const True) (validateSecretName raw) === ok
    , testProperty "stored names: nonempty, no LF" $
        \(Bytes raw) -> (storedName raw /= Nothing) === (not (B.null raw) && not (BC.elem '\n' raw))
    ]

payloadTests :: TestTree
payloadTests =
  testGroup
    "payload codec"
    [ testProperty "round trip over arbitrary secret bytes" $
        \(Stored name) (Bytes secret) ->
          decodePayload (encodePayload name secret) === Just (Payload name secret)
    , testProperty "the name ends at the first LF" $
        \(Stored name) (Bytes secret) ->
          fmap payloadSecret (decodePayload (encodePayload name (secret <> "\n" <> secret))) === Just (secret <> "\n" <> secret)
    , testCase "empty secret is readable" $ decodePayload "name\n" @?= Payload <$> storedName "name" <*> Just ""
    , testCase "trailing newlines preserved" $ fmap payloadSecret (decodePayload "n\nv\n\n") @?= Just "v\n\n"
    , testCase "missing LF is unreadable" $ decodePayload "no newline" @?= Nothing
    , testCase "empty name is unreadable" $ decodePayload "\nsecret" @?= Nothing
    , testCase "legacy tab name decodes" $ fmap (storedNameBytes . payloadName) (decodePayload "a\tb\nv") @?= Just "a\tb"
    ]

key1 :: B.ByteString
key1 = "AGE-SECRET-KEY-1QYQSZQGPQYQSZQGPQYQSZQGPQYQSZQGPQYQSZQGPQYQSZQGPQYQSWRWSX7"

identityTests :: TestTree
identityTests =
  testGroup
    "identity line"
    [ testCase "first noncomment line after trimming" $
        fmap candidateBytes (authoritativeIdentity ("# created\n\n  " <> key1 <> " \r\nsomething else\n")) @?= Right key1
    , testCase "later invalid line ignored" $
        fmap candidateBytes (authoritativeIdentity (key1 <> "\nnot a key\n")) @?= Right key1
    , testCase "invalid first entry rejected even if a later one is valid" $
        authoritativeIdentity ("garbage\n" <> key1 <> "\n") @?= Left NotX25519Identity
    , testCase "plugin identity rejected" $
        authoritativeIdentity "AGE-PLUGIN-YUBIKEY-1QQQQQQ\n" @?= Left NotX25519Identity
    , testCase "post-quantum identity rejected" $
        authoritativeIdentity "AGE-SECRET-KEY-PQ-1QQQQQQ\n" @?= Left NotX25519Identity
    , testCase "lowercase rejected (Go requires the uppercase type)" $
        authoritativeIdentity (BC.map toLowerC key1) @?= Left NotX25519Identity
    , testCase "only comments" $ authoritativeIdentity "# a\n#b\n\n" @?= Left NoIdentityLine
    , testCase "empty file" $ authoritativeIdentity "" @?= Left NoIdentityLine
    , testCase "Unicode space trimmed" $
        fmap candidateBytes (authoritativeIdentity ("\xc2\xa0" <> key1 <> "\xe2\x80\x83")) @?= Right key1
    ]
  where
    toLowerC c = if c >= 'A' && c <= 'Z' then toEnum (fromEnum c + 32) else c

locationTests :: TestTree
locationTests =
  testGroup
    "store location"
    [ testCase "override cleaned like the files inside it" $
        resolveStorePaths Linux env {envSecretStoreDir = Just "rel//dir/"}
          @?= Right (StorePaths "rel/dir" "rel/dir/secrets" "rel/dir/identity.txt" "rel/dir/recipient.txt")
    , testCase "a dot-dot after a component is removed lexically for the root too" $
        fmap storeRoot (resolveStorePaths Linux env {envSecretStoreDir = Just "base/link/.."}) @?= Right "base"
    , testCase "relative and dot roots" $ do
        fmap storeRoot (resolveStorePaths Linux env {envSecretStoreDir = Just "./store/."}) @?= Right "store"
        fmap storeIdentityFile (resolveStorePaths Linux env {envSecretStoreDir = Just "."}) @?= Right "identity.txt"
        fmap storeRoot (resolveStorePaths Linux env {envSecretStoreDir = Just "../.."}) @?= Right "../.."
    , testCase "override with glob characters stays literal" $
        fmap storeSecretsDir (resolveStorePaths Linux env {envSecretStoreDir = Just "/s/[x]*"}) @?= Right "/s/[x]*/secrets"
    , testCase "Linux XDG" $ fmap storeRoot (resolveStorePaths Linux env {envXdgConfigHome = Just "/x"}) @?= Right "/x/himitsu-bako"
    , testCase "Linux relative XDG rejected" $
        resolveStorePaths Linux env {envXdgConfigHome = Just "x", envHome = Just "/h"} @?= Left XdgConfigHomeRelative
    , -- One location for privacy, publication, discovery and the lock:
      -- every file of a bare-drive root lies in that drive's current
      -- directory, as Go 1.1.0's filepath.Join put it.
      testCase "Windows drive-relative and drive-rooted overrides" $
        mapM_
          ( \(dir, root, secrets, ident) ->
              fmap (\p -> (storeRoot p, storeSecretsDir p, storeIdentityFile p, storeRecipientFile p)) (resolveStorePaths Windows env {envSecretStoreDir = Just dir})
                @?= Right (root, secrets, ident, take (length ident - length ("identity.txt" :: String)) ident ++ "recipient.txt")
          )
          [ ("C:", "C:.", "C:secrets", "C:identity.txt")
          , ("C:folder", "C:folder", "C:folder\\secrets", "C:folder\\identity.txt")
          , ("C:\\folder", "C:\\folder", "C:\\folder\\secrets", "C:\\folder\\identity.txt")
          , ("C:folder\\..", "C:.", "C:secrets", "C:identity.txt")
          , ("C:.", "C:.", "C:secrets", "C:identity.txt")
          , ("C:\\", "C:\\", "C:\\secrets", "C:\\identity.txt")
          , ("x\\..\\c:foo", ".\\c:foo", ".\\c:foo\\secrets", ".\\c:foo\\identity.txt")
          ]
    , -- The managed directory entry checked for privacy: the same rule on
      -- both path syntaxes. A bare drive and a drive root have no entry
      -- name of their own (resolved completely); a trailing separator is
      -- removed only where that changes the path (so "C:\\" terminates).
      testCase "entry spelling (Windows syntax)" $
        mapM_
          (\(i, o') -> (i, entrySpelling windowsOps i) @?= (i, o'))
          [ ("C:.", ResolveFully "C:")
          , ("C:", ResolveFully "C:")
          , ("C:\\", ResolveFully "C:\\")
          , ("C:folder", EntryItself "C:folder")
          , ("C:\\folder\\", EntryItself "C:\\folder")
          , ("C:\\folder\\.", EntryItself "C:\\folder")
          , ("C:folder\\..", ResolveFully "C:folder\\..")
          , (".\\c:foo", EntryItself ".\\c:foo")
          ]
    , testCase "entry spelling (POSIX syntax)" $
        mapM_
          (\(i, o') -> (i, entrySpelling posixOps i) @?= (i, o'))
          [ ("/", ResolveFully "/")
          , ("", ResolveFully ".")
          , (".", ResolveFully ".")
          , ("a/", EntryItself "a")
          , ("a/.", EntryItself "a")
          , ("a//", EntryItself "a")
          , ("a/..", ResolveFully "a/..")
          , ("/s/link", EntryItself "/s/link")
          ]
    , testCase "Windows APPDATA as a bare drive" $
        fmap storeSecretsDir (resolveStorePaths Windows env {envAppData = Just "D:"}) @?= Right "D:himitsu-bako\\secrets"
    , testCase "Linux HOME fallback" $ fmap storeRoot (resolveStorePaths Linux env {envHome = Just "/h/"}) @?= Right "/h/.config/himitsu-bako"
    , testCase "empty values are unset" $
        resolveStorePaths Linux env {envSecretStoreDir = Just "", envXdgConfigHome = Just "", envHome = Just ""} @?= Left NeitherXdgNorHome
    , testCase "macOS ignores XDG" $
        fmap storeRoot (resolveStorePaths Darwin env {envXdgConfigHome = Just "/x", envHome = Just "/Users/a"})
          @?= Right "/Users/a/Library/Application Support/himitsu-bako"
    , testCase "macOS needs HOME" $ resolveStorePaths Darwin env @?= Left HomeUndefined
    , testCase "Windows AppData" $
        fmap storeIdentityFile (resolveStorePaths Windows env {envAppData = Just "C:\\Users\\a\\AppData\\Roaming"})
          @?= Right "C:\\Users\\a\\AppData\\Roaming\\himitsu-bako\\identity.txt"
    , testCase "Windows needs AppData" $ resolveStorePaths Windows env {envHome = Just "/h"} @?= Left AppDataUndefined
    ]
  where
    env = EnvSnapshot Nothing Nothing Nothing Nothing

parsed :: [B.ByteString] -> Either FlagError Options
parsed = parseOptions

defaults :: Options
defaults = Options False False False False False 30 []

cliTests :: TestTree
cliTests =
  testGroup
    "command line"
    [ testCase "short and long save" $ do
        parsed ["-s"] @?= Right defaults {optSave = True}
        parsed ["--save"] @?= Right defaults {optSave = True}
    , testCase "explicit boolean values" $ do
        parsed ["-s=false"] @?= Right defaults
        parsed ["--delete=1", "-d=F"] @?= Right defaults
        parsed ["-r=T"] @?= Right defaults {optRename = True}
        parsed ["-s=yes"] @?= Left (InvalidBool "s" "yes")
    , testCase "timeout forms" $ do
        parsed ["--timeout=5"] @?= Right defaults {optTimeout = 5}
        parsed ["-timeout", "7"] @?= Right defaults {optTimeout = 7}
        parsed ["--timeout", "0x10"] @?= Right defaults {optTimeout = 16}
        parsed ["--timeout=010"] @?= Right defaults {optTimeout = 8}
        parsed ["--timeout=0b11"] @?= Right defaults {optTimeout = 3}
        parsed ["--timeout=0o17"] @?= Right defaults {optTimeout = 15}
        parsed ["--timeout=1_000"] @?= Right defaults {optTimeout = 1000}
        parsed ["--timeout=+3"] @?= Right defaults {optTimeout = 3}
        parsed ["--timeout=-3"] @?= Right defaults {optTimeout = -3}
    , testCase "timeout syntax errors" $ do
        parsed ["--timeout=abc"] @?= Left (InvalidInt "timeout" "abc" IntSyntax)
        parsed ["--timeout="] @?= Left (InvalidInt "timeout" "" IntSyntax)
        parsed ["--timeout=08"] @?= Left (InvalidInt "timeout" "08" IntSyntax)
        parsed ["--timeout=0x"] @?= Left (InvalidInt "timeout" "0x" IntSyntax)
        parsed ["--timeout=_1"] @?= Left (InvalidInt "timeout" "_1" IntSyntax)
        parsed ["--timeout=1__0"] @?= Left (InvalidInt "timeout" "1__0" IntSyntax)
        parsed ["--timeout=1.5"] @?= Left (InvalidInt "timeout" "1.5" IntSyntax)
        parsed ["--timeout"] @?= Left (MissingArgument "timeout")
    , testCase "timeout range" $ do
        parsed ["--timeout=9223372036854775807"] @?= Right defaults {optTimeout = 9223372036854775807}
        parsed ["--timeout=9223372036854775808"] @?= Left (InvalidInt "timeout" "9223372036854775808" IntRange)
        parsed ["--timeout=-9223372036854775808"] @?= Right defaults {optTimeout = -9223372036854775808}
        -- Go reports the range error before reaching the invalid digit.
        parsed ["--timeout=99999999999999999999x"] @?= Left (InvalidInt "timeout" "99999999999999999999x" IntRange)
    , testCase "flag syntax errors" $ do
        parsed ["---s"] @?= Left (BadFlagSyntax "---s")
        parsed ["-=x"] @?= Left (BadFlagSyntax "-=x")
        parsed ["-x"] @?= Left (UndefinedFlag "x")
        parsed ["--timeoutx=1"] @?= Left (UndefinedFlag "timeoutx")
    , testCase "flags stop at the first positional and at --" $ do
        parsed ["name", "-s"] @?= Right defaults {optPositionals = ["name", "-s"]}
        parsed ["--", "-s"] @?= Right defaults {optPositionals = ["-s"]}
        parsed ["-"] @?= Right defaults {optPositionals = ["-"]}
        parsed ["-s", "--", "x"] @?= Right defaults {optSave = True, optPositionals = ["x"]}
    , testCase "repeated flags: last wins" $ parsed ["--timeout=1", "-timeout=2"] @?= Right defaults {optTimeout = 2}
    , testCase "precedence: help, version, actions, timeout" $ do
        interpretOptions defaults {optHelp = True, optSave = True, optDelete = True} @?= Right ShowHelp
        interpretOptions defaults {optVersion = True, optTimeout = -1} @?= Right ShowVersion
        interpretOptions defaults {optSave = True, optRename = True, optTimeout = -1} @?= Left ChooseOneAction
        interpretOptions defaults {optTimeout = -1} @?= Left NegativeTimeout
        interpretOptions defaults {optTimeout = 9223372037} @?= Left TimeoutTooLarge
        fmap (const ()) (interpretOptions defaults {optTimeout = 9223372036}) @?= Right ()
    , testCase "positional checks" $ do
        selectAction defaults {optSave = True, optPositionals = ["x"]} @?= Left SaveTakesNoName
        selectAction defaults {optDelete = True, optPositionals = ["x"]} @?= Left DeleteTakesNoName
        selectAction defaults {optRename = True, optPositionals = ["x"]} @?= Left RenameTakesNoName
        selectAction defaults {optPositionals = ["a", "b c"]} @?= Right (RevealExact "a b c" 30)
        selectAction defaults {optPositionals = [""]} @?= Right (RevealExact "" 30)
        selectAction defaults {optTimeout = 0} @?= Right (RevealWithPicker 0)
    , testProperty "decimal timeouts round trip" $
        \(NonNegative n) -> parsed ["--timeout=" <> BC.pack (show (n :: Integer))] === Right defaults {optTimeout = n}
    ]

backendTests :: TestTree
backendTests =
  testGroup
    "clipboard backend selection"
    [ testCase "X11-only session with wl-clipboard installed uses xclip" $
        selectWriter (Session False True) (`elem` ["wl-copy", "wl-paste", "xclip"]) @?= Just XClip
    , testCase "Wayland preferred when Wayland and Xwayland both apply" $
        selectWriter (Session True True) (`elem` ["wl-copy", "wl-paste", "xclip"]) @?= Just WaylandClipboard
    , testCase "macOS tools first by availability" $
        selectReader (Session True True) (`elem` ["pbpaste", "wl-paste"]) @?= Just MacPasteboard
    , testCase "no session: Windows executables remain as fallback (WSL)" $
        selectWriter (Session False False) (`elem` ["wl-copy", "xclip", "powershell.exe"]) @?= Just PowerShell
    , testCase "clip.exe only: write-only" $ do
        selectWriter (Session False False) (== "clip.exe") @?= Just ClipExe
        selectReader (Session False False) (== "clip.exe") @?= Nothing
        matchingReader ClipExe (const True) @?= Nothing
    , testCase "nothing suitable" $ selectWriter (Session False False) (`elem` ["wl-copy", "xclip"]) @?= Nothing
    , testCase "reader and writer are separate capabilities" $
        (selectReader (Session False True) (`elem` ["xsel", "xclip"]), selectWriter (Session False True) (== "xsel"))
          @?= (Just XClip, Just XSel)
    , testCase "matching reader follows the writing backend" $ do
        matchingReader XSel (const True) @?= Just (Tool "xsel" ["--clipboard", "--output"])
        matchingReader WaylandClipboard (== "wl-copy") @?= Nothing
    , testCase "backend codes round trip" $ map (backendFromCode . backendCode) allBackends @?= map Just allBackends
    , testCase "Wayland access: a name (explicit or default) is preferred over an inherited descriptor" $ do
        waylandAccess (Just "wayland-1") Nothing False @?= WaylandNamed
        waylandAccess (Just "wayland-1") (Just "71") False @?= WaylandNamed
        waylandAccess Nothing (Just "71") True @?= WaylandNamed
        waylandAccess (Just "") Nothing True @?= WaylandNamed
        waylandAccess Nothing (Just "71") False @?= WaylandDescriptorOnly
        waylandAccess (Just "") (Just "") False @?= NoWayland
        waylandUsable NoWayland @?= False
        waylandUsable WaylandNamed @?= True
        waylandUsable WaylandDescriptorOnly @?= False
    ]

cleanerPolicyTests :: TestTree
cleanerPolicyTests =
  testGroup
    "cleaner policy"
    [ testCase "timeout zero schedules nothing" $ planCleaner 0 "x" (Just ()) @?= NoCleaner
    , testCase "empty value schedules nothing" $ planCleaner 30 "" (Just ()) @?= NoCleaner
    , testCase "empty value without reader: still nothing" $ planCleaner 30 "" (Nothing :: Maybe ()) @?= NoCleaner
    , testCase "nonempty without matching reader warns" $ planCleaner 30 "x" (Nothing :: Maybe ()) @?= NoMatchingReader
    , testCase "nonempty with reader schedules" $ planCleaner 1 "x" (Just 'r') @?= ScheduleCleaner 'r'
    , testCase "same contents clear" $ decideClear "v\n" (ObservedContents "v\n") @?= ClearClipboard
    , testCase "different contents stay" $ decideClear "v\n" (ObservedContents "v") @?= LeaveClipboard
    , testCase "failed observation stays" $ decideClear "v" ObservationFailed @?= LeaveClipboard
    , testProperty "clears exactly on equality" $
        \(Bytes a) (Bytes b) -> (decideClear a (ObservedContents b) == ClearClipboard) === (a == b)
    , testCase "deadline arithmetic does not wrap at the maximum timeout" $
        deadlineNanos (2 ^ (62 :: Int)) (fromInteger maxTimeoutSeconds) @?= 2 ^ (62 :: Int) + 9223372036 * 1000000000
    , testCase "sleep chunks are bounded" $ do
        remainingMicros (10 ^ (30 :: Int)) 0 @?= 3600 * 1000000
        remainingMicros 0 5 @?= 0
        remainingMicros 1500 0 @?= 2
    ]

protocolTests :: TestTree
protocolTests =
  testGroup
    "cleaner handoff framing"
    [ testProperty "header round trip" $
        \(Bytes v) (Positive t) -> not (B.null v) ==>
          forAll (elements allBackends) $ \b ->
            let frame = encodeFrame (Frame b (fromInteger t) v)
             in decodeHeader (B.take headerLength frame) === Right (b, fromInteger t, B.length v)
                  .&&. B.drop headerLength frame === v
    , testCase "bad magic" $ decodeHeader (B.replicate headerLength 0) @?= Left BadMagic
    , testCase "short header" $ decodeHeader "HBKCLR" @?= Left BadMagic
    , testCase "unknown backend" $ decodeHeader (frameMagic <> "\x09" <> B.replicate 7 0 <> "\x01" <> B.replicate 7 0 <> "\x01") @?= Left UnknownBackend
    , testCase "zero timeout refused" $
        decodeHeader (B.take headerLength (encodeFrame (Frame XClip 0 "x"))) @?= Left BadTimeout
    , testCase "zero length refused" $
        decodeHeader (B.take headerLength (encodeFrame (Frame XClip 1 ""))) @?= Left BadLength
    , testCase "handshake bytes are distinct" $ length (nub [readyByte, commitByte, armedByte]) @?= 3
    , -- The producer encodes any value length; the decoder accepts every
      -- nonzero length an Int can hold, so no representable value is
      -- refused (formerly anything above 256 MiB was).
      testCase "length boundaries: every nonzero Int length is accepted" $
        mapM_
          (\n -> decodeHeader (encodeHeader ClipExe 30 n) @?= Right (ClipExe, 30, n))
          [1, 256 * 1024 * 1024, 256 * 1024 * 1024 + 1, 2 ^ (32 :: Int), maxBound]
    , testCase "length boundaries: lengths beyond Int are refused" $
        mapM_
          (\w -> decodeHeader (rawHeader w) @?= Left BadLength)
          [fromIntegral (maxBound :: Int) + 1, maxBound :: Word64]
    , testCase "header length is fixed" $ B.length (encodeHeader XSel 1 1) @?= headerLength
    , testCase "segments: around the piece size" $
        mapM_
          ( \n -> do
              let v = B.pack (take n (cycle [0 .. 250]))
                  pieces = segments v
              B.concat pieces @?= v
              map B.length pieces @?= replicate (n `div` segmentLength) segmentLength ++ [n `mod` segmentLength | n `mod` segmentLength /= 0]
          )
          [0, 1, segmentLength - 1, segmentLength, segmentLength + 1, 2 * segmentLength, 3 * segmentLength + 7]
    , testProperty "segments reassemble the value in nonempty bounded pieces" $
        \(Bytes v) -> let pieces = segments v in B.concat pieces === v .&&. all (\p -> not (B.null p) && B.length p <= segmentLength) pieces
    ]
  where
    -- A header whose length field holds an arbitrary 64-bit value.
    rawHeader :: Word64 -> B.ByteString
    rawHeader w = B.take (headerLength - 8) (encodeHeader XClip 1 1) <> B.pack [fromIntegral (w `shiftR` (8 * i)) | i <- [7, 6 .. 0]]

ageFailureTests :: TestTree
ageFailureTests =
  testGroup
    "age failure classification (age v1.3.1 catalogue)"
    [ testCase "record-local diagnostics" $
        mapM_ (\m -> classifyDecryptFailure (ExitFailure 1) m @?= RecordUnreadable) recordLocalSamples
    , testCase "infrastructure diagnostics" $
        mapM_ (\m -> classifyDecryptFailure (ExitFailure 1) m @?= DecryptInfrastructure) infrastructureSamples
    , testCase "other exit statuses are infrastructure" $ do
        classifyDecryptFailure (ExitFailure 2) "age: error: bad header MAC\n" @?= DecryptInfrastructure
        classifyDecryptFailure (ExitFailure (-13)) "" @?= DecryptInfrastructure
        classifyDecryptFailure ExitSuccess "" @?= DecryptInfrastructure
    , testCase "a warning line makes it unknown" $
        classifyDecryptFailure (ExitFailure 1) "age: warning: something\nage: error: bad header MAC\n" @?= DecryptInfrastructure
    ]

recordLocalSamples :: [B.ByteString]
recordLocalSamples =
  [ "age: error: no identity matched any of the recipients\nage: report unexpected or unhelpful errors at https://filippo.io/age/report\n"
  , "age: error: failed to read header: parsing age header: file is empty\n"
  , "age: error: failed to read header: parsing age header: unexpected intro: \"not an age file at all\\n\"\n"
  , "age: error: failed to read header: parsing age header: failed to read header: EOF\n"
  , "age: error: failed to read header: failed to parse header: failed to read line: EOF\n"
  , "age: error: failed to read nonce: EOF\n"
  , "age: error: failed to read nonce: unexpected EOF\n"
  , "age: error: failed to decrypt and authenticate payload chunk, file may be corrupted or tampered with\n"
  , "age: error: bad header MAC\n"
  , "age: error: invalid header intro\nage: hint: it looks like this file was corrupted by PowerShell redirection\nage: hint: consider using -o or -a to encrypt files in PowerShell\n"
  , "age: error: file is passphrase-encrypted but identities were specified with -i/--identity or -j\nage: hint: remove all -i/--identity/-j flags to decrypt passphrase-encrypted files\n"
  ]

infrastructureSamples :: [B.ByteString]
infrastructureSamples =
  [ "age: error: failed to read header: parsing age header: failed to read intro: read /s/dir.age: is a directory\n"
  , "age: error: failed to open input file \"/s/x\": open /s/x: permission denied\n"
  , "age: error: failed to open input file \"/s/x\": open /s/x: no such file or directory\n"
  , "age: error: failed to read nonce: read /s/x: input/output error\n"
  , "age: error: reading \"-\": failed to read \"-\": error at line 1: malformed secret key\n"
  , "age: error: something new\n"
  , ""
  , "unexpected output\n"
  ]

toolPathTests :: TestTree
toolPathTests =
  testGroup
    "tool search (Go exec.LookPath order)"
    [ testCase "POSIX: empty and relative entries are relative candidates, in order" $
        searchCandidates Linux (Just "/usr/bin::rel:/bin") Nothing False "age"
          @?= [Candidate "/usr/bin/age" False, Candidate "./age" True, Candidate "rel/age" True, Candidate "/bin/age" False]
    , testCase "POSIX: a leading dot entry comes first" $
        map candidateRelative (searchCandidates Darwin (Just ".:/opt/bin") Nothing False "fzf") @?= [True, False]
    , testCase "POSIX: no PATH, or an empty one, has no candidates" $ do
        searchCandidates Linux Nothing Nothing False "age" @?= []
        searchCandidates Linux (Just "") Nothing False "age" @?= []
    , testCase "Windows: implicit current directory first, PATHEXT order, empty entries skipped" $
        searchCandidates Windows (Just "C:\\bin;;rel") Nothing False "age"
          @?= [ Candidate ".\\age.com" True, Candidate ".\\age.exe" True, Candidate ".\\age.bat" True, Candidate ".\\age.cmd" True
              , Candidate "C:\\bin\\age.com" False, Candidate "C:\\bin\\age.exe" False, Candidate "C:\\bin\\age.bat" False, Candidate "C:\\bin\\age.cmd" False
              , Candidate "rel\\age.com" True, Candidate "rel\\age.exe" True, Candidate "rel\\age.bat" True, Candidate "rel\\age.cmd" True
              ]
    , testCase "Windows: PATH elements may be quoted (Go splitList)" $ do
        splitListWindows "\"C:\\Program Files\\Age\";C:\\bin" @?= ["C:\\Program Files\\Age", "C:\\bin"]
        splitListWindows "\"C:\\a;b\";D:\\x" @?= ["C:\\a;b", "D:\\x"]
        splitListWindows "C:\\bin;;rel" @?= ["C:\\bin", "", "rel"]
        splitListWindows "" @?= []
        map candidatePath (searchCandidates Windows (Just "\"C:\\Program Files\\Age\";C:\\bin") (Just ".exe") True "age")
          @?= ["C:\\Program Files\\Age\\age.exe", "C:\\bin\\age.exe"]
        map candidateRelative (searchCandidates Windows (Just "\"rel dir\";C:rel") (Just ".exe") True "age") @?= [True, True]
    , testCase "Windows: NoDefaultCurrentDirectoryInExePath, a name with an extension, PATHEXT" $
        searchCandidates Windows (Just "D:\\t;C:rel") (Just ".EXE") True "clip.exe"
          @?= [Candidate "D:\\t\\clip.exe" False, Candidate "D:\\t\\clip.exe.exe" False, Candidate "C:rel\\clip.exe" True, Candidate "C:rel\\clip.exe.exe" True]
    ]

selectionTests :: TestTree
selectionTests =
  testGroup
    "picker framing"
    [ testCase "labels stay on one row" $ pickerLabel (stored "a\tb\rc") @?= "a\\tb\\rc"
    , testCase "rows are index, tab, label" $ pickerInput [stored "x", stored "y z"] @?= "1\tx\n2\ty z\n"
    , testCase "a tab or CR and its backslash spelling are shown differently" $ do
        pickerLabel (stored "a\tb") @?= "a\\tb"
        pickerLabel (stored "a\\tb") @?= "a\\\\tb"
        pickerLabel (stored "a\rb") @?= "a\\rb"
        pickerLabel (stored "a\\rb") @?= "a\\\\rb"
        let names = [stored "a\tb", stored "a\\tb"]
        resolveSelection names "1\ta\\tb\n" @?= Right 0
        resolveSelection names "2\ta\\\\tb\n" @?= Right 1
        resolveSelection names "2\ta\\tb\n" @?= Left UnrecognizedSelection
    , testCase "ordinary names are shown as they are" $
        mapM_ (\n -> pickerLabel (stored n) @?= n) ["azure-token", "with space", "Ümlaut", "a/b"]
    , testCase "identical names stay separate rows" $ do
        let names = [stored "same", stored "same"]
        pickerLabel (names !! 0) @?= pickerLabel (names !! 1)
        resolveSelection names "1\tsame\n" @?= Right 0
        resolveSelection names "2\tsame\n" @?= Right 1
    , -- Over an alphabet made of the characters the escaping touches, so
      -- that collisions would be found if the rendering allowed them.
      testProperty "distinct names have distinct labels" $
        let gen = BC.pack <$> (choose (1, 6) >>= \k -> vectorOf k (elements "abtr\\\t\r"))
         in forAll gen $ \x -> forAll gen $ \y ->
              x /= y ==> pickerLabel (stored x) =/= pickerLabel (stored y)
    , -- Pairs built to collide if the escape itself were ambiguous: a name
      -- with a tab or CR against the same name with that character spelled
      -- as backslash-t or backslash-r.
      testProperty "a delimiter and its backslash spelling never share a label" $
        let gen = BC.pack <$> (choose (0, 5) >>= \k -> vectorOf k (elements "abtr\\\t\r"))
         in forAll gen $ \pre -> forAll gen $ \post -> forAll (elements [('\t', "\\t"), ('\r', "\\r")]) $ \(c, spelled) ->
              pickerLabel (stored (pre <> BC.singleton c <> post)) =/= pickerLabel (stored (pre <> spelled <> post))
    , testProperty "distinct names have distinct labels (any stored name)" $
        \(Stored a) (Stored b) -> storedNameBytes a /= storedNameBytes b ==> pickerLabel a =/= pickerLabel b
    , testCase "malformed and unknown selections rejected" $ do
        let names = [stored "x"]
        resolveSelection names "" @?= Left EmptySelection
        resolveSelection names "x" @?= Left UnrecognizedSelection
        resolveSelection names "2\tx" @?= Left UnrecognizedSelection
        resolveSelection names "0\tx" @?= Left UnrecognizedSelection
        resolveSelection names "1\ty" @?= Left UnrecognizedSelection
        resolveSelection names "01\tx" @?= Left UnrecognizedSelection
        resolveSelection names "1\tx\n1\tx\n" @?= Left UnrecognizedSelection
    , testProperty "every offered row resolves to its own position" $
        \(NonEmpty storedList) ->
          let names = map unStored storedList
              rows = BC.lines (pickerInput names)
           in length rows === length names
                .&&. map (resolveSelection names) rows === map Right [0 .. length names - 1]
    ]
  where
    stored raw = maybe (error "fixture") id (storedName raw)

planTests :: TestTree
planTests =
  testGroup
    "store decisions"
    [ -- Bounded model of a resolver that finds an entry under another
      -- spelling than the one listed (here: Unicode normalization).
      testCase "entry spelling: listed exactly, or identified by the entry's identity" $ do
        let ids :: [(String, Maybe Int)] -> [(String, Maybe Int)]
            ids = id
        resolveSpelling "a.age" ["a.age", "b.age"] Nothing (ids []) @?= Just "a.age"
        -- A case alias accepted only when it is the same entry.
        resolveSpelling "A.AGE" ["a.age", "b.age"] (Just 1) (ids [("a.age", Just 1), ("b.age", Just 2)]) @?= Just "a.age"
        resolveSpelling "A.AGE" ["a.age", "b.age"] (Just 3) (ids [("a.age", Just 1), ("b.age", Just 2)]) @?= Nothing
        -- Case-sensitive, normalization-insensitive model: the requested
        -- decomposed name resolves to the composed entry, while a distinct
        -- wrong-case entry is also listed; only the identity decides.
        resolveSpelling "e\x301.age" ["\xe9.age", "\xc9.age"] (Just 5) (ids [("\xe9.age", Just 5), ("\xc9.age", Just 6)]) @?= Just "\xe9.age"
        resolveSpelling "e\x301.age" ["\xe9.age", "\xc9.age"] (Just 6) (ids [("\xe9.age", Just 5), ("\xc9.age", Just 6)]) @?= Just "\xc9.age"
        -- Hard links share an identity: ambiguous.
        resolveSpelling "X.age" ["x.age", "y.age"] (Just 7) (ids [("x.age", Just 7), ("y.age", Just 7)]) @?= Nothing
        -- An observation that failed gives no evidence.
        resolveSpelling "X.age" ["x.age"] Nothing (ids [("x.age", Just 7)]) @?= Nothing
        resolveSpelling "X.age" ["x.age", "y.age"] (Just 7) (ids [("x.age", Just 7), ("y.age", Nothing)]) @?= Nothing
    , testCase "a truncated dependency chain would hide a conflict" $ do
        -- identity.txt -> recipient.txt: replacing recipient.txt changes
        -- the identity. With the chain cut after the first entry (a link
        -- target that could not be read) the planner would allow it,
        -- which is why such a chain is a failed scan, not a short one.
        let parent = ParentId 1 4
            ident = EntryKey parent "identity.txt" True
            recip = EntryKey parent "recipient.txt" True
        null (dependencyConflicts [ReplaceEntry recip] [Dependent ident [ident, recip]]) @?= False
        null (dependencyConflicts [ReplaceEntry recip] [Dependent ident [ident]]) @?= True
    , testCase "an unresolved spelling would have hidden a dependency" $ do
        -- With the listed spelling the dependency is found; with the
        -- requested spelling it is not, which is why such a key is refused.
        let parent = ParentId 1 2
            listed = EntryKey parent "\xe9.age" True
            requested = EntryKey parent "e\x301.age" True
            dependent = Dependent (EntryKey parent "link.age" True) [EntryKey parent "link.age" True, listed]
        null (dependencyConflicts [RemoveEntry listed] [dependent]) @?= False
        null (dependencyConflicts [RemoveEntry requested] [dependent]) @?= True
    , testCase "save overwrites the first match and retires later duplicates" $
        planSave (sn "a") [e 1 Unreadable, e 2 (readable "b"), e 3 (readable "a"), e 4 (readable "a")]
          @?= Overwrite (e 3 (readable "a")) [e 4 (readable "a")]
    , testCase "save creates when no readable match" $ planSave (sn "a") [e 1 Unreadable] @?= CreateNew
    , testCase "rename to the same name succeeds without scanning" $ planRename (st "a") (sn "a") [] @?= AlreadyNamed
    , testCase "rename collision" $ planRename (st "a") (sn "b") [e 1 (readable "b")] @?= NameTaken
    , testCase "rename free" $ planRename (st "a") (sn "c") [e 1 (readable "b")] @?= RenameTo (sn "c")
    , testCase "rename is exact: no normalization" $ planRename (st "a") (sn "A") [e 1 (readable "a")] @?= RenameTo (sn "A")
    , testCase "symbolic dependent blocks a change" $
        dependencyConflicts [ReplaceEntry (k 1)] [Dependent (k 2) [k 2, k 1], Dependent (k 1) [k 1]] @?= [k 2]
    , testCase "independent entries do not block" $
        dependencyConflicts [RemoveEntry (k 1)] [Dependent (k 2) [k 2], Dependent (k 1) [k 1]] @?= []
    , testCase "an entry changed by the same plan is intended" $
        dependencyConflicts [ReplaceEntry (k 1), RemoveEntry (k 2)] [Dependent (k 2) [k 2, k 1]] @?= []
    , testCase "identity depending on the recipient blocks its refresh" $
        dependencyConflicts [ReplaceEntry (k 9)] [Dependent (k 0) [k 0, k 9, k 5]] @?= [k 0]
    , testCase "dangling link into a new name blocks creation" $
        dependencyConflicts [CreateEntry (k 7)] [Dependent (k 3) [k 3, k 7]] @?= [k 3]
    , testCase "case-distinct existing entries stay distinct (A.age deleted, a.age links to it)" $
        dependencyConflicts [RemoveEntry (named True "A.age")] [Dependent (named True "a.age") [named True "a.age", named True "A.age"]]
          @?= [named True "a.age"]
    , testCase "an independent case-distinct entry does not block" $
        dependencyConflicts [RemoveEntry (named True "A.age")] [Dependent (named True "a.age") [named True "a.age"]] @?= []
    , testCase "a link spelled in other case to a not-yet-existing name blocks (conservative)" $
        dependencyConflicts [CreateEntry (named False "New.age")] [Dependent (named True "x.age") [named True "x.age", named False "NEW.AGE"]]
          @?= [named True "x.age"]
    , testCase "sameEntry: exact for existing entries, folded otherwise" $ do
        sameEntry (named True "A.age") (named True "a.age") @?= False
        sameEntry (named True "A.age") (named False "a.age") @?= True
        sameEntry (named True "A.age") (EntryKey (ParentId 9 9) "A.age" True) @?= False
    ]
  where
    sn raw = either (error "fixture") id (validateSecretName raw)
    st raw = maybe (error "fixture") id (storedName raw)
    readable = Readable . st
    k :: Int -> EntryKey
    k n = EntryKey (ParentId 1 2) ("secret." ++ show n ++ ".age") True
    named exists n = EntryKey (ParentId 1 2) n exists
    e n state = Entry ("/s/secret." ++ show n ++ ".age") (k n) state

isolationTests :: TestTree
isolationTests =
  testGroup
    "descriptor isolation decision"
    [ testCase "range marking establishes closure without a listing" $
        decideIsolation SlotsOpen RangeMarked Nothing @?= Right ()
    , testCase "fallback listing with every descriptor marked or vanished" $
        decideIsolation SlotsOpen (RangeUnavailable "ENOSYS") (Just (Listed [Marked, Vanished, Marked])) @?= Right ()
    , testCase "an empty listing (only 0-2 open) is closure" $
        decideIsolation SlotsOpen (RangeUnavailable "ENOSYS") (Just (Listed [])) @?= Right ()
    , testCase "no range marking and no listing refuses" $
        assertLeft (decideIsolation SlotsOpen (RangeUnavailable "ENOSYS") (Just (ListingFailed "no /proc")))
    , testCase "no range marking and no listing attempted refuses" $
        assertLeft (decideIsolation SlotsOpen (RangeUnavailable "ENOSYS") Nothing)
    , testCase "any failed mark refuses" $
        assertLeft (decideIsolation SlotsOpen (RangeUnavailable "ENOSYS") (Just (Listed [Marked, MarkFailed 6144 "EPERM"])))
    , testCase "unfillable standard slots refuse even with range marking" $
        assertLeft (decideIsolation (SlotsUnfillable "no /dev/null") RangeMarked Nothing)
    ]
  where
    assertLeft r = case r of
      Left _ -> pure ()
      Right () -> assertFailure "expected a refusal"
