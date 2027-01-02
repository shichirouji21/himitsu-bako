-- | E1: the pure rules, tested directly (no clipboard, file system, clock or
-- external command). Expected values come from docs/contract.md and Go's
-- documented behaviour, not from this implementation.
{-# OPTIONS_GHC -Wno-orphans -Wno-incomplete-uni-patterns #-}
module Main (main) where

import qualified Data.ByteString as B (ByteString, all, drop, elem, empty, filter, init, isPrefixOf, last, length, map, null, pack, singleton, take, takeEnd, takeWhile, unpack)
import qualified Data.ByteString.Char8 as BC (pack)
import Data.Char (chr)
import Data.Int (Int64)
import Data.Maybe (isNothing)
import Test.QuickCheck
import Test.Tasty
import Test.Tasty.HUnit
import Test.Tasty.QuickCheck (testProperty)

import HimitsuBako.Core.Args hiding (interpret)
import qualified HimitsuBako.Core.Args as Args (interpret)
import HimitsuBako.Core.Clear
import HimitsuBako.Core.Enclave
import HimitsuBako.Core.Error
import HimitsuBako.Core.FsString
import HimitsuBako.Core.Identity
import HimitsuBako.Core.Location
import HimitsuBako.Core.Name
import HimitsuBako.Core.ProtectedFile
import HimitsuBako.Core.Quote
import HimitsuBako.Core.Records
import HimitsuBako.Core.Secret
import HimitsuBako.Core.StoreState
import HimitsuBako.Core.Tools

main :: IO ()
main = defaultMain (testGroup "core" [args, macArgs, ints, quote, names, payload, location, identity, tools, records, fsString, errors, clear, storeStates, enclaveFile, failures, migration])

b :: String -> B.ByteString
b = BC.pack

instance Arbitrary B.ByteString where
  arbitrary = B.pack <$> arbitrary
  shrink = map B.pack . shrink . B.unpack

-- ------------------------------------------------------------------ C1

-- | The grammar on Linux, which is the baseline's.
interpret :: [B.ByteString] -> Either ArgError Request
interpret = Args.interpret Linux

-- | Three more flags on macOS, and nothing else changes there.
macArgs :: TestTree
macArgs =
  testGroup
    "the identity's flags (macOS)"
    [ testCase "each form" $ do
        mac ["--migrate"] @?= act (ModeIdentity MigrateIdentity) []
        mac ["-migrate"] @?= act (ModeIdentity MigrateIdentity) []
        mac ["--migrate=true"] @?= act (ModeIdentity MigrateIdentity) []
        mac ["--backup", "a b"] @?= act (ModeIdentity (BackupIdentity (b "a b"))) []
        mac ["-backup=x=y"] @?= act (ModeIdentity (BackupIdentity (b "x=y"))) []
        mac ["--restore", "-s"] @?= act (ModeIdentity (RestoreIdentity (b "-s"))) []
        mac ["--restore="] @?= act (ModeIdentity (RestoreIdentity B.empty)) []
    , testCase "a flag switched off is no action" $ mac ["--migrate=false", "x"] @?= act ModeReveal ["x"]
    , testCase "a missing or malformed value" $ do
        mac ["--backup"] @?= Left (FlagError (b "flag needs an argument: -backup"))
        mac ["--migrate=7"] @?= Left (FlagError (b "invalid boolean value \"7\" for -migrate: parse error"))
    , testCase "one action" $
        mapM_ (\a -> mac a @?= Left ChooseOneAction)
          [["--migrate", "-s"], ["--backup=x", "--restore=x"], ["-d", "--restore", "x"], ["--migrate", "--backup", "x"]]
    , testCase "no name" $ do
        command (ModeIdentity MigrateIdentity) 30 [b "x"] @?= Left (IdentityActionWithName (b "migrate"))
        command (ModeIdentity (BackupIdentity (b "f"))) 30 [b "x"] @?= Left (IdentityActionWithName (b "backup"))
        command (ModeIdentity (RestoreIdentity (b "f"))) 30 [] @?= Right (CmdIdentity (RestoreIdentity (b "f")))
    , testCase "after a name or -- they are names" $ do
        mac ["x", "--migrate"] @?= act ModeReveal ["x", "--migrate"]
        mac ["--", "--migrate"] @?= act ModeReveal ["--migrate"]
    , testCase "help and version come first" $ do
        mac ["--migrate", "-h"] @?= Right Help
        mac ["--backup=x", "-v"] @?= Right Version
    , testCase "undefined flags on Linux, as before" $
        mapM_ (\(a, n) -> interpret (map b a) @?= Left (FlagError (b ("flag provided but not defined: -" ++ n))))
          [(["--migrate"], "migrate"), (["--backup", "x"], "backup"), (["-restore=x"], "restore")]
    , testProperty "without the three flags macOS reads every argument list as Linux does" $
        forAll (listOf (elements (map b ["-s", "-d", "-r", "--save=false", "--timeout", "--timeout=0", "7", "-", "--", "x", "", "-h", "-v", "--x", "-=", "---s"]))) $ \as ->
          Args.interpret MacOS as === Args.interpret Linux as
    , testCase "the usage names them on macOS only" $ do
        let has x t = any ((b x `B.isPrefixOf`) . (`B.drop` t)) [0 .. B.length t]
        map (\f -> (has f (usage MacOS (b "hb")), has f (usage Linux (b "hb")))) ["--migrate", "--backup FILE", "--restore FILE"] @?= replicate 3 (True, False)
    ]
  where
    mac = Args.interpret MacOS . map b
    act m rest = Right (Act m 30 (map b rest))

args :: TestTree
args =
  testGroup
    "arguments (C1)"
    [ testCase "help wins over version and actions" $ do
        interpret [b "-h", b "-v"] @?= Right Help
        interpret [b "-v", b "-s", b "-d"] @?= Right Version
        interpret [b "--timeout=-5", b "-h"] @?= Right Help
    , testCase "one action" $ interpret [b "-s", b "-d"] @?= Left ChooseOneAction
    , testCase "actions before the timeout" $ interpret [b "-s", b "-r", b "--timeout=-1"] @?= Left ChooseOneAction
    , testCase "negative timeout" $ interpret [b "--timeout", b "-3"] @?= Left NegativeTimeout
    , testCase "flags end at the first positional" $
        interpret [b "bravo", b "--timeout=0"] @?= Right (Act ModeReveal 30 [b "bravo", b "--timeout=0"])
    , testCase "-- terminates, - is a name" $ do
        interpret [b "--", b "-s"] @?= Right (Act ModeReveal 30 [b "-s"])
        interpret [b "-"] @?= Right (Act ModeReveal 30 [b "-"])
    , testCase "words join with one space" $
        command ModeReveal 0 [b "", b "bravo", b ""] @?= Right (CmdRevealName (b " bravo ") 0)
    , testCase "an action takes no name" $ command ModeSave 30 [b "x"] @?= Left (ActionWithName 's')
    , testCase "single and double dash, both value forms" $ do
        interpret [b "-timeout=0", b "x"] @?= Right (Act ModeReveal 0 [b "x"])
        interpret [b "-timeout", b "0", b "x"] @?= Right (Act ModeReveal 0 [b "x"])
        interpret [b "--save=false", b "-s=true"] @?= Right (Act ModeSave 30 [])
        interpret [b "--timeout=-1", b "--timeout=0"] @?= Right (Act ModeReveal 0 [])
    , testCase "flag package errors" $ do
        interpret [b "--bogus"] @?= Left (FlagError (b "flag provided but not defined: -bogus"))
        interpret [b "---x"] @?= Left (FlagError (b "bad flag syntax: ---x"))
        interpret [b "--=x"] @?= Left (FlagError (b "bad flag syntax: --=x"))
        interpret [b "--timeout"] @?= Left (FlagError (b "flag needs an argument: -timeout"))
        interpret [b "--timeout=5s"] @?= Left (FlagError (b "invalid value \"5s\" for flag -timeout: parse error"))
        interpret [b "--timeout=99999999999999999999"]
          @?= Left (FlagError (b "invalid value \"99999999999999999999\" for flag -timeout: value out of range"))
        interpret [b "-s=maybe"] @?= Left (FlagError (b "invalid boolean value \"maybe\" for -s: parse error"))
        interpret [b "-v="] @?= Left (FlagError (b "invalid boolean value \"\" for -v: parse error"))
    , testCase "forms Go rejects" $ do
        interpret [b "-sd"] @?= Left (FlagError (b "flag provided but not defined: -sd"))
        interpret [b "--sav"] @?= Left (FlagError (b "flag provided but not defined: -sav"))
        interpret [b "--timeout5"] @?= Left (FlagError (b "flag provided but not defined: -timeout5"))
        interpret [b "-RTS"] @?= Left (FlagError (b "flag provided but not defined: -RTS"))
        interpret [b "-h", b "--bogus"] @?= Left (FlagError (b "flag provided but not defined: -bogus"))
    , testCase "+RTS words are names" $
        interpret [b "+RTS", b "-N2", b "-RTS"] @?= Right (Act ModeReveal 30 [b "+RTS", b "-N2", b "-RTS"])
    , testCase "the hidden cleaner spelling is an undefined flag for Go" $
        interpret [b "--internal-clipboard-cleaner"]
          @?= Left (FlagError (b "flag provided but not defined: -internal-clipboard-cleaner"))
    , testProperty "argument lists without a leading dash reveal by name" $
        forAll (listOf1 (B.pack <$> listOf (choose (0x30, 0x7a)))) $ \ws ->
          interpret ws === Right (Act ModeReveal 30 ws)
    ]

ints :: TestTree
ints =
  testGroup
    "strconv.ParseInt(s, 0, 64)"
    [ testCase "bases and signs" $ do
        parseGoInt (b "010") @?= Right 8
        parseGoInt (b "0x1e") @?= Right 30
        parseGoInt (b "0X1E") @?= Right 30
        parseGoInt (b "0b11") @?= Right 3
        parseGoInt (b "0o17") @?= Right 15
        parseGoInt (b "+5") @?= Right 5
        parseGoInt (b "-0") @?= Right 0
        parseGoInt (b "0") @?= Right 0
        parseGoInt (b "00") @?= Right 0
    , testCase "underscores" $ do
        parseGoInt (b "1_0") @?= Right 10
        parseGoInt (b "0_1") @?= Right 1
        parseGoInt (b "0x_1") @?= Right 1
        parseGoInt (b "1__0") @?= Left GoSyntax
        parseGoInt (b "_1") @?= Left GoSyntax
        parseGoInt (b "1_") @?= Left GoSyntax
    , testCase "syntax" $ mapM_ (\s -> parseGoInt (b s) @?= Left GoSyntax) ["", "+", "-", "0x", "5s", " 5", "1.5", "08", "0b2", "x"]
    , testCase "range boundaries" $ do
        parseGoInt (b "9223372036854775807") @?= Right 9223372036854775807
        parseGoInt (b "9223372036854775808") @?= Left GoRange
        parseGoInt (b "-9223372036854775808") @?= Right (-9223372036854775808)
        parseGoInt (b "-9223372036854775809") @?= Left GoRange
        parseGoInt (b "99999999999999999999x") @?= Left GoRange
    , testProperty "every Int64 in decimal parses to itself" $ \(n :: Int64) ->
        parseGoInt (b (show n)) === Right (toInteger n)
    , testProperty "every non-negative Int64 in hex parses to itself" $ \(NonNegative (n :: Int64)) ->
        parseGoInt (b ("0x" ++ showHex' (toInteger n))) === Right (toInteger n)
    ]
  where
    showHex' 0 = "0"
    showHex' n = go n ""
      where
        go 0 acc = acc
        go k acc = go (k `div` 16) ("0123456789abcdef" !! fromInteger (k `mod` 16) : acc)

-- ------------------------------------------------------------------ C3

quote :: TestTree
quote =
  testGroup
    "Go %q (C3)"
    [ testCase "examples" $ do
        goQuote (b "alpha") @?= b "\"alpha\""
        goQuote (b "a\"b\\c") @?= b "\"a\\\"b\\\\c\""
        goQuote (b "a\x01\&b\x1b\&c\x7f\&d") @?= b "\"a\\x01b\\x1bc\\x7fd\""
        goQuote (b "bad \xff\xfe name") @?= b "\"bad \\xff\\xfe name\""
        goQuote (b "caf\xe9") @?= b "\"caf\\xe9\""
        goQuote (b "\t\n\r") @?= b "\"\\t\\n\\r\""
        goQuote (utf8 "日本語 \"q\"") @?= utf8 "\"日本語 \\\"q\\\"\""
        goQuote (utf8 "a\x00a0\&b\x200b\&c\x00ad\&d") @?= b "\"a\\u00a0b\\u200bc\\u00add\""
        goQuote (utf8 "key \x1F511") @?= utf8 "\"key \x1F511\""
        goQuote (B.pack [0xed, 0xa0, 0x80]) @?= b "\"\\xed\\xa0\\x80\""
        goQuote (B.pack [0xc0, 0xaf]) @?= b "\"\\xc0\\xaf\""
    , testProperty "quoted, and every printable ASCII byte but \" and \\ kept" $ \s ->
        let q = goQuote s
            plain = B.filter (\w -> w >= 0x20 && w < 0x7f && w /= 34 && w /= 92) s
         in B.take 1 q == b "\"" && B.takeEnd 1 q == b "\"" && B.all (`B.elem` q) plain
    ]

utf8 :: String -> B.ByteString
utf8 = fromFsString

-- ------------------------------------------------------------------ C4, C5

names :: TestTree
names =
  testGroup
    "names (C4)"
    [ testCase "entered names" $ do
        validateEntered (b "") @?= Left NameEmpty
        validateEntered (b "a\tb") @?= Left NameHasTabOrNewline
        validateEntered (b "a\rb") @?= Left NameHasTabOrNewline
        isRight' (validateEntered (b " ")) @?= True
        isRight' (validateEntered (b "bad \xff")) @?= True
        isRight' (validateEntered (b "a\x01")) @?= True
    , testCase "typed lines" $ do
        trimTypedLine (b "crlf\r") @?= b "crlf"
        trimTypedLine (b "multi\r\r") @?= b "multi"
        trimTypedLine (b "  keep  ") @?= b "  keep  "
    , testProperty "only trailing CR and LF go" $ \s ->
        let t = trimTypedLine s
         in t `B.isPrefixOf` s && B.all (`elem` [10, 13]) (B.drop (B.length t) s)
              && (B.null t || B.last t `notElem` [10, 13])
    ]
  where
    isRight' = either (const False) (const True)

payload :: TestTree
payload =
  testGroup
    "payload (C5)"
    [ testProperty "name LF secret round-trips, secret bytes exact" $ \(n0 :: B.ByteString) s ->
        let n = B.filter (/= 10) n0
         in not (B.null n) ==>
              case mkStored n of
                Nothing -> property False
                Just name -> fmap (\(nm, sec) -> (storedBytes nm, secretBytes sec)) (decodePayload (encodePayload name (mkSecret s))) === Just (n, s)
                  .&&. payloadBytes (encodePayload name (mkSecret s)) === n <> B.singleton 10 <> s
    , testCase "unreadable payloads" $ do
        isNothing (decodePayload (mkPayload (b "no newline"))) @?= True
        isNothing (decodePayload (mkPayload (b "\nsecret"))) @?= True
        fmap (secretBytes . snd) (decodePayload (mkPayload (b "n\n"))) @?= Just B.empty
        fmap (secretBytes . snd) (decodePayload (mkPayload (b "n\nv\n\n"))) @?= Just (b "v\n\n")
    ]

-- ------------------------------------------------------------------ C6

location :: TestTree
location =
  testGroup
    "store location (C6)"
    [ testCase "SECRET_STORE_DIR wins, kept as given; paths below cleaned" $ do
        let Right st = resolveStore Linux (env [("SECRET_STORE_DIR", "/a/./b/../c//"), ("HOME", "/h")])
        storeDir st @?= b "/a/./b/../c//"
        identityFile st @?= b "/a/c/identity.txt"
        secretsDir st @?= b "/a/c/secrets"
    , testCase "relative SECRET_STORE_DIR" $
        fmap identityFile (resolveStore MacOS (env [("SECRET_STORE_DIR", "rel/st")])) @?= Right (b "rel/st/identity.txt")
    , testCase "empty SECRET_STORE_DIR falls back" $
        fmap storeDir (resolveStore Linux (env [("SECRET_STORE_DIR", ""), ("HOME", "/h")])) @?= Right (b "/h/.config/himitsu-bako")
    , testCase "macOS ignores XDG_CONFIG_HOME" $
        fmap storeDir (resolveStore MacOS (env [("HOME", "/h"), ("XDG_CONFIG_HOME", "/x")]))
          @?= Right (b "/h/Library/Application Support/himitsu-bako")
    , testCase "Linux XDG_CONFIG_HOME" $ do
        fmap storeDir (resolveStore Linux (env [("XDG_CONFIG_HOME", "/x//"), ("HOME", "/h")])) @?= Right (b "/x/himitsu-bako")
        resolveStore Linux (env [("XDG_CONFIG_HOME", "rel")]) @?= Left (b "path in $XDG_CONFIG_HOME is relative")
        fmap storeDir (resolveStore Linux (env [("XDG_CONFIG_HOME", ""), ("HOME", "/h")])) @?= Right (b "/h/.config/himitsu-bako")
    , testCase "missing HOME is an error, never replaced" $ do
        resolveStore MacOS (env []) @?= Left (b "$HOME is not defined")
        resolveStore MacOS (env [("HOME", "")]) @?= Left (b "$HOME is not defined")
        resolveStore Linux (env []) @?= Left (b "neither $XDG_CONFIG_HOME nor $HOME are defined")
    , testCase "filepath.Clean" $
        mapM_
          (\(i, o) -> cleanPath (b i) @?= b o)
          [ ("", "."), (".", "."), ("abc", "abc"), ("abc/def", "abc/def"), ("a/b/c", "a/b/c"), ("..", "..")
          , ("../..", "../.."), ("../../abc", "../../abc"), ("/abc", "/abc"), ("/", "/"), ("abc/", "abc")
          , ("abc/def/", "abc/def"), ("a/b/c/", "a/b/c"), ("./", "."), ("../", ".."), ("/abc/", "/abc"), ("//abc", "/abc")
          , ("///abc", "/abc"), ("//abc//", "/abc"), ("abc//", "abc"), ("abc/./def", "abc/def"), ("/./abc/def", "/abc/def")
          , ("abc/.", "abc"), ("abc/def/ghi/../jkl", "abc/def/jkl"), ("abc/def/../ghi/../jkl", "abc/jkl"), ("abc/def/..", "abc")
          , ("abc/def/../..", "."), ("/abc/def/../..", "/"), ("abc/def/../../..", ".."), ("/abc/def/../../..", "/")
          , ("abc/def/../../../ghi/jkl/../../../mno", "../../mno"), ("/../abc", "/abc"), ("abc/./../def", "def")
          , ("abc//./../def", "def"), ("abc/../../././../def", "../../def")
          ]
    ]
  where
    env kvs k = lookup k [(b x, b y) | (x, y) <- kvs]

-- ------------------------------------------------------------------ C11, A2

identity :: TestTree
identity =
  testGroup
    "identity (C11, A2)"
    [ testCase "the first non-empty non-# line, trimmed" $ do
        firstKeyLine (b "# created\n\n  " <> key <> b " \r\nlater\n") @?= Just key
        firstKeyLine (b "# only comments\n   \n") @?= Nothing
        firstKeyLine B.empty @?= Nothing
    , testCase "a valid X25519 key; text after it is ignored" $ do
        isRight' (readIdentity (key <> b "\nthis line is junk\n")) @?= True
        isRight' (readIdentity (b "   # indented comment\n" <> key)) @?= True
    , testCase "rejected before any age process sees them" $ do
        problem (readIdentity (b "not-a-key\n"))
          @?= Just (InvalidIdentity (b "malformed secret key: separator '1' at invalid position: pos=-1, len=9"))
        isLeft' (readIdentity (B.map lower key)) @?= True
        isLeft' (readIdentity (B.init key <> b "Q")) @?= True
        isLeft' (readIdentity (b "AGE-SECRET-KEY-PQ-1VXWANXAN8KWQ3TJ634NVQPKV6CH3N8SK2YT2YZDAD5UNSYJ6L0WQU046ND\n" <> key)) @?= True
        isLeft' (readIdentity (b "AGE-PLUGIN-FOO-1QYQSZQGPQYQSZQGPQYQSZQGPQYQSZQGPQYQSZQGPQYQSZQGPQYQS3PGXNK\n" <> key)) @?= True
        problem (readIdentity (b "")) @?= Just NoIdentity
    , testCase "Go's strings.TrimSpace (Unicode white space by rune; an invalid byte is not space)" $ do
        trimSpace (b "\xc2\xa0" <> key <> b "\xe2\x80\x83") @?= key
        trimSpace (b "\t\v\f\r \xe3\x80\x80x\xe2\x80\xa8\xe2\x80\xa9\xe2\x80\xaf\xe2\x81\x9f\xe1\x9a\x80\xc2\x85") @?= b "x"
        trimSpace (b "\xa0" <> key) @?= b "\xa0" <> key
        trimSpace (key <> b "\x85") @?= key <> b "\x85"
        trimSpace (b "\xe2\x80\x8b") @?= b "\xe2\x80\x8b"  -- U+200B is not white space
        trimSpace (b "\xe2\x80\x8a\xe2\x80\x80") @?= B.empty  -- U+200A, U+2000
        trimSpace (b "\xe2\x80\x8c") @?= b "\xe2\x80\x8c"  -- U+200C is not white space
        firstKeyLine (b "\xc2\xa0\n" <> key) @?= Just key
        firstKeyLine (b "\xc2\xa0" <> key <> b "\xe2\x80\x83\n") @?= Just key
    , testCase "an invalid byte makes the key line mixed case (Go's ToLower/ToUpper give U+FFFD)" $ do
        problem (readIdentity (b "\xa0" <> key)) @?= Just (InvalidIdentity (b "malformed secret key: mixed case"))
        problem (readIdentity (key <> b "\x85")) @?= Just (InvalidIdentity (b "malformed secret key: mixed case"))
    , testCase "age's bech32 checks go by rune (value) at byte offsets" $ do
        problem (readIdentity (b "\xe2\x80\x8b" <> key))
          @?= Just (InvalidIdentity (b "malformed secret key: invalid character human-readable part: s[0]=8203"))
        problem (readIdentity (b "AGE-SECRET-KEY-1\xe2\x80\x8b\&CF30R8YKNDDKZ7NL9A44NK0TM9KX9KVKCGAHR47EWUR5TW7RJU0QNHXHH8"))
          @?= Just (InvalidIdentity (b "malformed secret key: invalid character data part: s[0]=8203"))
    , testCase "D4 and D6: the save's identity decision" $ do
        identityAction IdPresent False IdPresent @?= UseExisting
        identityAction IdPresent True IdAbsent @?= UseExisting
        identityAction IdAbsent False IdAbsent @?= CreateNew
        identityAction IdAbsent True IdAbsent @?= RefuseMissing
        identityAction IdAbsent True IdDangling @?= RefuseMissing
        identityAction IdDangling True IdDangling @?= RefuseMissing
        identityAction IdDangling False IdDangling @?= RefuseDangling
        identityAction IdAbsent True IdPresent @?= UseExisting  -- a concurrent first save published it
        identityAction IdDangling True IdPresent @?= UseExisting
    ]
  where
    key = b "AGE-SECRET-KEY-1CF30R8YKNDDKZ7NL9A44NK0TM9KX9KVKCGAHR47EWUR5TW7RJU0QNHXHH8"
    problem = either Just (const Nothing)
    lower w = if w >= 65 && w <= 90 then w + 32 else w
    isRight' = either (const False) (const True)
    isLeft' = not . isRight'

-- ------------------------------------------------------------------ C13, C10, D3, D15

tools :: TestTree
tools =
  testGroup
    "tools (C13, C10, D3, D15)"
    [ testCase "PATH candidates" $ do
        pathCandidates Nothing (b "fzf") @?= []
        pathCandidates (Just B.empty) (b "fzf") @?= []
        pathCandidates (Just (b ":")) (b "fzf") @?= [Candidate (b "fzf") True, Candidate (b "fzf") True]
        pathCandidates (Just (b "/a//b/:rel")) (b "x") @?= [Candidate (b "/a/b/x") False, Candidate (b "rel/x") True]
    , testCase "the first executable hit decides; relative makes it unavailable" $ do
        firstHit [(Candidate (b "rel/x") True, Executable), (Candidate (b "/a/x") False, Executable)] @?= Nothing
        firstHit [(Candidate (b "/d/x") False, Directory), (Candidate (b "/n/x") False, NotExecutable), (Candidate (b "/a/x") False, Executable)]
          @?= Just (b "/a/x")
    , testCase "the baseline order, reader and writer separately" $ do
        pick Reader ["pbpaste", "wl-paste", "xclip"] noX @?= Just (b "pbpaste", [])
        pick Reader ["wl-paste", "xclip", "xsel"] noX @?= Just (b "wl-paste", [b "--no-newline"])
        pick Writer ["xclip", "xsel"] noX @?= Just (b "xclip", map b ["-selection", "clipboard", "-in"])
        pick Reader ["xsel"] noX @?= Just (b "xsel", map b ["--clipboard", "--output"])
        pick Writer ["wl-paste", "xclip"] noX @?= Just (b "xclip", map b ["-selection", "clipboard", "-in"])
        pick Reader [] noX @?= Nothing
    , testCase "D3: X11 only in the one state" $ do
        let x11 = Session False True False
        pick Reader ["wl-paste", "xclip"] x11 @?= Just (b "xclip", map b ["-selection", "clipboard", "-out"])
        pick Reader ["wl-paste", "xsel"] x11 @?= Just (b "xsel", map b ["--clipboard", "--output"])
        pick Reader ["wl-paste", "xclip"] (Session True True False) @?= Just (b "wl-paste", [b "--no-newline"])
        pick Reader ["wl-paste", "xclip"] (Session False False False) @?= Just (b "wl-paste", [b "--no-newline"])
        pick Reader ["wl-paste", "xclip"] (Session False True True) @?= Just (b "wl-paste", [b "--no-newline"])
        pick Reader ["pbpaste", "wl-paste", "xclip"] x11 @?= Just (b "pbpaste", [])
        pick Writer ["wl-copy"] x11 @?= Just (b "wl-copy", [])
    , testCase "D15: wl-copy with a non-empty secret, a usable runtime directory" $ do
        let good = RuntimeDir (b "/run/user/1") True True True
        d15Tmpdir Wl Writer True (Just good) @?= Just (b "/run/user/1")
        d15Tmpdir Wl Writer False (Just good) @?= Nothing
        d15Tmpdir Xclip Writer True (Just good) @?= Nothing
        d15Tmpdir Wl Reader True (Just good) @?= Nothing
        d15Tmpdir Wl Writer True (Just good {runtimeOwned = False}) @?= Nothing
        d15Tmpdir Wl Writer True (Just good {runtimeWritable = False}) @?= Nothing
        d15Tmpdir Wl Writer True (Just good {runtimeIsDir = False}) @?= Nothing
        d15Tmpdir Wl Writer True (Just good {runtimePath = b "rel"}) @?= Nothing
        d15Tmpdir Wl Writer True Nothing @?= Nothing
    , testCase "fzf arguments" $
        fzfArgs (b "secret> ") @?= map b ["--delimiter=\t", "--with-nth=1", "--no-multi", "--prompt=secret> "]
    ]
  where
    noX = Session False False False
    pick role avail s = (\bk -> (backendName bk, backendArgs bk)) <$> chooseBackend role (\n -> n `elem` map b avail) s

-- ------------------------------------------------------------------ C8, C9, D5, D14

records :: TestTree
records =
  testGroup
    "records (C8, D5, D14)"
    [ testCase "a tool failure is never unreadable" $
        discovery [(b "/s/a.age", Decrypted (nm "a")), (b "/s/b.age", ToolFailureOutcome (b "killed")), (b "/s/c.age", Unreadable)]
          @?= Left (b "killed")
    , testCase "duplicates: lowest path first" $
        map recordPath (matchesFor (nm "dup") disc) @?= [b "/s/1.age", b "/s/3.age"]
    , testCase "fzf input by name, equal names by path" $
        fzfInput disc @?= b "dup\t/s/1.age\ndup\t/s/3.age\nzeta\t/s/2.age\n"
    , testCase "selection: an offered path, the record's own name (D5)" $ do
        parseSelection disc (b "dup\t/s/3.age\n") @?= Just (Record (b "/s/3.age") (nm "dup"))
        parseSelection disc (b "impostor\t/s/2.age\r\n") @?= Just (Record (b "/s/2.age") (nm "zeta"))
        parseSelection disc (b "ghost\t/home/bystander.txt\n") @?= Nothing
        parseSelection disc (b "alpha\n") @?= Nothing
        parseSelection disc (b "\t/s/1.age\n") @?= Nothing
        parseSelection disc (b "dup\t\n") @?= Nothing
        parseSelection disc B.empty @?= Nothing
    , testCase "record names" $ do
        isRecordName (b ".secret.X.age") @?= True
        isRecordName (b "secret.x.age.bak") @?= False
    ]
  where
    nm s = maybe (error "empty") id (mkStored (b s))
    Right disc =
      discovery
        [ (b "/s/1.age", Decrypted (nm "dup"))
        , (b "/s/2.age", Decrypted (nm "zeta"))
        , (b "/s/3.age", Decrypted (nm "dup"))
        , (b "/s/4.age", Unreadable)
        ]

-- ------------------------------------------------------------------ INV-06

fsString :: TestTree
fsString =
  testGroup
    "bytes to process arguments (INV-06)"
    [ testProperty "every byte string survives the round trip" $ \s -> fromFsString (toFsString s) === s
    , testProperty "UTF-8 text survives too" $ \(s :: String) ->
        let t = filter (\c -> c < chr 0xD800 || c > chr 0xDFFF) s
         in fromFsString (toFsString (fromFsString t)) === fromFsString t
    , testCase "high bytes become round-trip escapes" $ toFsString (B.pack [0x41, 0xff]) @?= "A\xDCFF"
    ]

-- ------------------------------------------------------------------ texts

errors :: TestTree
errors =
  testGroup
    "messages"
    [ testCase "flag error: line, usage, Error line" $
        renderError Linux (b "himitsu-bako") (ArgErr (FlagError (b "flag provided but not defined: -x")))
          @?= b "flag provided but not defined: -x\n" <> usage Linux (b "himitsu-bako") <> b "Error: flag provided but not defined: -x\n"
    , testCase "D11 synopsis" $
        B.takeWhile (/= 10) (usage Linux (b "himitsu-bako")) @?= b "Usage: himitsu-bako [--timeout=N] [-s|-d|-r|name]"
    , testCase "D2 and D9 texts" $ do
        renderError Linux B.empty NoReader @?= b "Error: no clipboard reader found. Install pbpaste, wl-paste, xclip, or xsel\n"
        renderError Linux B.empty AgeMissing
          @?= b "Error: age is not installed. Install age, for example: brew install age, apt install age, or dnf install age\n"
    , testCase "an OS error as Go writes it" $
        renderError Linux B.empty (IdentityRead (OsError (b "open") (b "/s/identity.txt") (b "no such file or directory") NotFound))
          @?= b "Error: open /s/identity.txt: no such file or directory\n"
    , testCase "D4 wording" $
        renderError Linux B.empty (IdentityMissingWithSecrets (b "/s/identity.txt"))
          @?= b "Error: identity file \"/s/identity.txt\" is missing but the store contains secrets; restore the identity file, or move the old secret files away to start a new store\n"
    , testCase "version" $ versionLine @?= b "himitsu-bako 2.0.3\n"
    , testCase "A5's allow-list of unreadable records" $ do
        map a5Unreadable [NotFound, Denied, LinkLoop, NotRegular] @?= [True, True, True, True]
        a5Unreadable OtherOs @?= False
    , testCase "the system's text of an IOException, as Go writes it" $ do
        ioCause "/s/x: openFile: does not exist (No such file or directory)" @?= b "no such file or directory"
        ioCause "posix_spawnp: permission denied (Permission denied)" @?= b "permission denied"
        ioCause "user error (no pipe)" @?= b "no pipe"
        ioCause "fdRead: end of file" @?= b "end of file"
    , testCase "D16: a duplicate is removed only if its second look shows the saved name" $ do
        let Just n = mkStored (b "dup")
            Just o = mkStored (b "other")
        removeDuplicate n (Decrypted n) @?= True
        removeDuplicate n (Decrypted o) @?= False
        removeDuplicate n Unreadable @?= False
        removeDuplicate n (ToolFailureOutcome (b "exit status 2")) @?= False
    , testCase "the environment as Go reads it (an entry without '=' is skipped)" $ do
        parseEnviron [b "A=1", b "NOEQUALS", b "B=x=y", b "A=2", b "=empty"]
          @?= [(b "A", b "1"), (b "B", b "x=y"), (b "A", b "2"), (B.empty, b "empty")]
        lookup (b "A") (parseEnviron [b "A=1", b "A=2"]) @?= Just (b "1")
    , testCase "D1: --clear-after is an undefined flag (never passed to a binary)" $
        either (\(FlagError l) -> l) (const B.empty) (interpret [b "--clear-after", b "1", b "x"])
          @?= b "flag provided but not defined: -clear-after"
    ]

-- ------------------------------------------------------------------ the cleaner (CL1, CL3, D13)

clear :: TestTree
clear =
  testGroup
    "clipboard cleaner (CL1, CL3, D13)"
    [ testProperty "the handoff carries any secret and delay exactly" $ \(NonNegative d) s ->
        let input = handoffHeader d (B.length s) <> s
         in fmap (\(d', sec) -> (d', secretBytes sec)) (parseHandoff input) === Just (d, s)
    , testProperty "an incomplete or overlong handoff is rejected" $ \(NonNegative d) s (Positive k) ->
        let full = handoffHeader d (B.length s) <> s
            short = B.take (B.length full - min k (B.length s + 1)) full
         in isNothing (parseHandoff short) .&&. isNothing (parseHandoff (full <> b "x"))
    , testCase "malformed headers" $ do
        mapM_ (\h -> isNothing (parseHandoff (b h)) @?= True)
          ["", "HBC1 1 0", "HBC2 1 0\n", "HBC1 -1 0\n", "HBC1 1 +0\n", "HBC1 1\n", "HBC1 1 0 0\n", "HBC1  1 0\n", "hbc1 1 0\n"]
        fmap (secretBytes . snd) (parseHandoff (b "HBC1 0 0\n")) @?= Just B.empty
        fmap fst (parseHandoff (b "HBC1 9223372036854775807000 1\nx")) @?= Just 9223372036854775807000
    , testCase "CL3: clear only the complete, non-empty secret read back" $ do
        let s = mkSecret (b "secret")
        shouldClear s (Just (mkSecret (b "secret"))) @?= True
        shouldClear s (Just (mkSecret (b "secre"))) @?= False
        shouldClear s (Just (mkSecret (b "secret\n"))) @?= False
        shouldClear s (Just (mkSecret (b "other"))) @?= False
        -- The same length, one byte flipped: kept (the comparison is by content, not length).
        shouldClear s (Just (mkSecret (b "secreT"))) @?= False
        shouldClear s (Just (mkSecret (b "Secret"))) @?= False
        shouldClear s Nothing @?= False
        shouldClear (mkSecret B.empty) (Just (mkSecret B.empty)) @?= False
    , testProperty "the delay is waited in full, in chunks of at most an hour" $ \(NonNegative ms) ->
        let cs = delayChunks ms
         in sum (map toInteger cs) === ms * 1000 .&&. all (\c -> c > 0 && c <= maxChunkMicros) cs
    , testCase "D13: a timeout beyond the runtime's largest delay is not shortened" $ do
        let ms = 9223372036854775807 * 1000
        take 3 (delayChunks ms) @?= replicate 3 maxChunkMicros
        delayChunks 0 @?= []
        delayChunks 1 @?= [1000]
    , testCase "a delay that crosses an hour boundary is split there and adds up" $ do
        let hour = 3600 * 1000 :: Integer
        delayChunks (hour - 1) @?= [fromInteger ((hour - 1) * 1000)]
        delayChunks hour @?= [maxChunkMicros]
        delayChunks (hour + 1) @?= [maxChunkMicros, 1000]
        delayChunks (2 * hour + 1500) @?= [maxChunkMicros, maxChunkMicros, 1500000]
        sum (map toInteger (delayChunks (5 * hour + 7))) @?= (5 * hour + 7) * 1000
    , testCase "the hidden entry is an undefined flag to the grammar (C1)" $
        either (\(FlagError l) -> l) (const B.empty) (interpret [cleanerArgument])
          @?= b "flag provided but not defined: -internal-clipboard-cleaner"
    ]

-- ------------------------------------------------------------------ the store's states on macOS

storeStates :: TestTree
storeStates =
  testGroup
    "states of a store (macOS)"
    [ testCase "the first look decides when it finds an identity" $ do
        storeState (There, Missing) Nothing @?= Legacy
        storeState (Missing, There) Nothing @?= Protected
        storeState (There, There) Nothing @?= Both
    , testCase "without an identity the records decide" $ do
        storeState none (Just (NoRecords, none)) @?= Empty
        storeState none (Just (Records, none)) @?= Lost
    , testCase "an identity that came during the listing is found by the second look" $ do
        storeState none (Just (Records, (There, Missing))) @?= Legacy
        storeState none (Just (Records, (Missing, There))) @?= Protected
        storeState none (Just (NoRecords, (There, There))) @?= Both
    , testCase "a look or a listing that fails is never an absence" $ do
        storeState (NoLook e1, There) Nothing @?= Unclear e1
        storeState (There, NoLook e1) Nothing @?= Unclear e1
        storeState (Missing, NoLook e1) Nothing @?= Unclear e1
        storeState none (Just (NoListing e2, none)) @?= Unclear e2
        storeState none (Just (NoRecords, (NoLook e1, Missing))) @?= Unclear e1
        storeState none (Just (Records, (Missing, NoLook e1))) @?= Unclear e1
    , testCase "a listing that fails does not matter beside an identity" $
        storeState none (Just (NoListing e2, (There, Missing))) @?= Legacy
    , testCase "a store that was not looked at completely is unclear, not empty" $
        (case storeState none Nothing of Unclear _ -> True; _ -> False) @?= True
    , testProperty "never empty or lost when a look failed or an identity is there" $
        forAll ((,,) <$> looks <*> elements [NoRecords, Records, NoListing e2] <*> looks) $ \(a, l, z) ->
          let s = storeState a (Just (l, z))
           in (s `elem` [Empty, Lost]) === (a == none && z == none && l `elem` [NoRecords, Records])
    , testCase "what each command does in each state" $
        -- The rows are the states, the columns the commands: use, save, migrate, backup, restore.
        [[action o s | o <- [Use, Save, Migrate, Backup, Restore]] | s <- [Empty, Legacy, Protected, Both, Lost, Unclear e1]]
          @?= [ [AsBefore, Provision, RefuseNothing, RefuseNothing, RestoreNew]
              , [AsBefore, AsBefore, MigrateNow, AsBefore, RefuseIdentity]
              , [Unprotect, Unprotect, AlreadyProtected, Unprotect, RefuseIdentity]
              , [RefuseBoth, RefuseBoth, FinishMigration, RefuseBoth, RefuseBoth]
              , [RefuseLost, RefuseLost, RefuseLost, RefuseLost, RestoreLost]
              , replicate 5 (RefuseUnclear e1)
              ]
    ]
  where
    none = (Missing, Missing)
    e1 = OsError (b "lstat") (b "/s/identity.txt") (b "permission denied") Denied
    e2 = OsError (b "open") (b "/s/secrets") (b "permission denied") Denied
    looks = (,) <$> look <*> look
    look = elements [Missing, There, NoLook e1]

-- ------------------------------------------------------------------ the protected identity's file

enclaveFile :: TestTree
enclaveFile =
  testGroup
    "identity.enclave"
    [ testProperty "what is written is read" $ \(NonEmptyBytes k) (NonEmptyBytes d) ->
        decoded (encodeProtected (Sealed k d)) === Right (k, d)
    , testCase "the layout, by hand" $
        encodeProtected (Sealed (b "KEY") (b "DATA!")) @?= b "himitsu-bako protected identity 1\n" <> B.pack [0, 3, 0, 5] <> b "KEYDATA!"
    , testProperty "every shorter and every longer file is refused" $ \(NonEmptyBytes k) (NonEmptyBytes d) (Positive n) ->
        let f = encodeProtected (Sealed k d)
         in isLeft' (decoded (B.take (n `mod` B.length f) f)) .&&. isLeft' (decoded (f <> b "\n"))
    , testCase "another version is told apart from damage" $ do
        decoded (b "himitsu-bako protected identity 2\n" <> B.pack [0, 1, 0, 1] <> b "ab") @?= Left OtherVersion
        decoded (b "himitsu-bako protected identity 17\nwhatever") @?= Left OtherVersion
        decoded B.empty @?= Left Malformed
        decoded (b "AGE-SECRET-KEY-1") @?= Left Malformed
        decoded (b "himitsu-bako protected identity \n") @?= Left Malformed
        decoded (b "himitsu-bako protected identity x\n") @?= Left Malformed
    , testCase "empty parts are refused" $ do
        decoded (encodeProtected (Sealed B.empty (b "x"))) @?= Left Malformed
        decoded (encodeProtected (Sealed (b "x") B.empty)) @?= Left Malformed
    , testProperty "any bytes are read or refused" $ \x -> decoded x `seq` True
    ]
  where
    decoded = fmap (\s -> (enclaveKey s, sealedBytes s)) . decodeProtected
    isLeft' = either (const True) (const False)

newtype NonEmptyBytes = NonEmptyBytes B.ByteString
  deriving (Show)

instance Arbitrary NonEmptyBytes where
  arbitrary = NonEmptyBytes . B.pack <$> resize 600 (listOf1 arbitrary)

-- ------------------------------------------------------------------ why macOS refused

failures :: TestTree
failures =
  testGroup
    "why an identity was not opened"
    [ testCase "the codes that were seen on a Mac" $ do
        failure (r UnsealLine la (-2)) @?= Cancelled
        failure (r UnsealLine la (-1004)) @?= NoQuestion
        failure (r UnsealLine la (-1)) @?= NotAuthorized
        failure (r OpenKey tk (-3)) @?= KeyUnusable
        failure (r OpenKey tk (-8)) @?= KeyUnusable
        failure (r UnsealLine tk (-3)) @?= KeyUnusable
        failure (r UnsealLine os (-50)) @?= NotDecrypted
    , testCase "the same code of another domain or step says nothing" $ do
        failure (r UnsealLine os (-2)) @?= Unexplained
        failure (r UnsealLine os (-3)) @?= Unexplained
        failure (r OpenKey os (-50)) @?= Unexplained
        failure (r OpenKey (b "") 0) @?= Unexplained
        failure (r UnsealLine (b "com.example") (-50)) @?= Unexplained
    , testCase "a token that did not answer is no unusable key" $
        map (failure . r UnsealLine tk) [-1, -2, -7] @?= replicate 3 Unexplained
    , testCase "no Enclave, and a key that could not be made" $ do
        failure (r MakeKey os (-25293)) @?= NoKeyMade
        failure (r ExportKey (b "") 0) @?= NoKeyMade
    ]
  where
    r = Refusal
    la = b "com.apple.LocalAuthentication"
    tk = b "CryptoTokenKit"
    os = b "NSOSStatusErrorDomain"

-- ------------------------------------------------------------------ what a migration asks of identity.txt

migration :: TestTree
migration =
  testGroup
    "identity.txt before a migration"
    [ testCase "a key with comments and empty lines is whole" $
        map furtherLine [key, key <> b "\n", b "# created\n# public key: age1\n" <> key <> b "\n\n  \n# end\n", b "\n" <> key <> b "\r\n"] @?= replicate 4 False
    , testCase "a further line would be lost" $
        map furtherLine [key <> b "\n" <> key <> b "\n", key <> b "\nx", b "#c\n" <> key <> b "\n\n  note"] @?= replicate 3 True
    , testCase "another key in a comment would be lost too" $ do
        map furtherKey [b "# age-secret-key-1old\n" <> key, key <> b "\n#" <> key, key <> b "\n" <> key, key <> b "\n# AGE-SECRET-KEY-PQ-1X", key <> b "\n  #x AGE-PLUGIN-SE-1X"]
          @?= replicate 5 True
        map furtherKey [key, b "# public key: age1\n" <> key <> b "\n# AGE-SECRET-KEY-... is secret\n", mempty] @?= replicate 3 False
    , testCase "the store's own directory is the one that its files' names lead to" $ do
        storeRoot (layout (b "/h/gone/../store/")) @?= b "/h/store"
        identityFile (layout (b "/h/gone/../store/")) @?= b "/h/store/identity.txt"
        storeRoot (layout (b "rel//x/../st")) @?= b "rel/st"
    ]
  where
    key = b "AGE-SECRET-KEY-1QQQ"
