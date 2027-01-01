# The native part on a real Mac

How `cbits/enclave.m` is tried with macOS's own Secure Enclave, apart from the product's test suites.

`Driver.hs` takes the place of `app/Main.hs` in a test build. That program is the product with a test entry in front, so
the native code, its foreign imports, the handling of signals and the linking are the product's own. The product has no
such entry.

Two builds are possible, each in two forms, `A` and `B`, that macOS takes for two different executables:

```sh
nix build .#legacyPackages.aarch64-darwin.hbtest.nativeTest.a

bash test/native/source.sh . "$work/source-a" A
bash .github/scripts/release/build-haskell.sh "$work/source-a" "$work/haskell" macos_arm64 "$work/a/himitsu-bako" "$work/a/himitsu-bako.map"
```

## Without a person

```sh
himitsu-bako native-test check "$new_directory"
```

It makes keys and forbids every question, so no dialog can appear. It shows that macOS refuses to decrypt without asking,
and how damaged and cut keys are told apart from that refusal. Status 3 means that no Enclave makes a key on this machine,
which says nothing about the code.

It does not show that anybody can open what was sealed. Only a person at the Mac can show that, with `make` and `open`:

```sh
himitsu-bako native-test make "$new_directory/file"
himitsu-bako native-test open "$new_directory/file" "test the protected file"   # asks for Touch ID or the password
```

The sealed line is a made-up one with the form of a key.
