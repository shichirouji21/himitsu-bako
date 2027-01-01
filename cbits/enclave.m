// The program's one native part, for macOS only: bytes encrypted to a key of this Mac's Secure Enclave, the
// same bytes back after macOS has asked its user, and the flush that a durable file needs there.
//
// Nothing is decided here: a caller gets the bytes, or the step that failed with the system's own error, by
// domain and code. No file is opened, read or written, and nothing is logged.
//
// The key is not stored in a Keychain: that needs an entitlement, and so a signing identity. It lives in the
// bytes that the Enclave gives for it, which are of use to this Enclave only. macOS has no public name for the
// attribute that holds them ("toid"); CryptoKit's documented dataRepresentation gives and takes the same bytes.
#import <Foundation/Foundation.h>
#import <LocalAuthentication/LocalAuthentication.h>
#import <Security/Security.h>
#include <errno.h>
#include <fcntl.h>
#include <stdlib.h>
#include <string.h>

enum { OK, MAKE_KEY, EXPORT_KEY, SEAL_LINE, OPEN_KEY, UNSEAL_LINE, TOO_LARGE };

static NSString *const keyBytes = @"toid";

// Linked with these frameworks, a program finds one variable more in its environment, and so would every tool that
// it starts: CoreFoundation adds it before main. This takes it away again when the program was not given it, which
// macOS tells a function of this kind. (A given value that CoreFoundation does not accept is replaced by it, and
// that stays so.)
__attribute__((constructor)) static void hb_given_environment(int count, char **arguments, char **given) {
    (void)count;
    (void)arguments;
    static const char name[] = "__CF_USER_TEXT_ENCODING=";
    for (; *given; given++) {
        if (!strncmp(*given, name, sizeof name - 1)) return;
    }
    unsetenv("__CF_USER_TEXT_ENCODING");
}

static SecKeyAlgorithm algorithm(void) {
    return kSecKeyAlgorithmECIESEncryptionCofactorVariableIVX963SHA256AESGCM;
}

// The step that failed and, where the system says why, its error.
static int failed(int step, CFErrorRef error, char domain[64], int64_t *code) {
    if (error) {
        if (!CFStringGetCString(CFErrorGetDomain(error), domain, 64, kCFStringEncodingUTF8)) domain[0] = 0;
        *code = CFErrorGetCode(error);
        CFRelease(error);
    }
    return step;
}

// Copies data out. On entry *size is the room there, afterwards the bytes used.
static BOOL give(CFDataRef data, uint8_t *to, size_t *size) {
    size_t n = (size_t)CFDataGetLength(data);
    if (n > *size) return NO;
    memcpy(to, CFDataGetBytePtr(data), n);
    *size = n;
    return YES;
}

int hb_enclave_wrap(const uint8_t *plain, size_t plain_size, uint8_t *key, size_t *key_size,
                    uint8_t *sealed, size_t *sealed_size, char domain[64], int64_t *code) {
    @autoreleasepool {
        CFErrorRef error = NULL;
        // User presence: Touch ID or the password of the Mac's user, asked by macOS for each use of the key.
        id access = CFBridgingRelease(SecAccessControlCreateWithFlags(
            NULL, kSecAttrAccessibleWhenUnlockedThisDeviceOnly,
            kSecAccessControlPrivateKeyUsage | kSecAccessControlUserPresence, &error));
        if (!access) return failed(MAKE_KEY, error, domain, code);
        NSDictionary *wanted = @{
            (id)kSecAttrKeyType : (id)kSecAttrKeyTypeECSECPrimeRandom,
            (id)kSecAttrKeySizeInBits : @256,
            (id)kSecAttrTokenID : (id)kSecAttrTokenIDSecureEnclave,
            (id)kSecPrivateKeyAttrs : @{(id)kSecAttrIsPermanent : @NO, (id)kSecAttrAccessControl : access},
        };
        id private = CFBridgingRelease(SecKeyCreateRandomKey((__bridge CFDictionaryRef)wanted, &error));
        if (!private) return failed(MAKE_KEY, error, domain, code);
        NSDictionary *attributes = CFBridgingRelease(SecKeyCopyAttributes((__bridge SecKeyRef)private));
        NSData *exported = attributes[keyBytes];
        id public = CFBridgingRelease(SecKeyCopyPublicKey((__bridge SecKeyRef)private));
        if (![exported isKindOfClass:[NSData class]] || !exported.length || !public) return EXPORT_KEY;
        NSData *bytes = [NSData dataWithBytesNoCopy:(void *)plain length:plain_size freeWhenDone:NO];
        NSData *out = CFBridgingRelease(SecKeyCreateEncryptedData((__bridge SecKeyRef)public, algorithm(),
                                                                  (__bridge CFDataRef)bytes, &error));
        if (!out) return failed(SEAL_LINE, error, domain, code);
        return give((__bridge CFDataRef)exported, key, key_size) && give((__bridge CFDataRef)out, sealed, sealed_size)
                   ? OK
                   : TOO_LARGE;
    }
}

// The one call that asks the user. It returns when the question is answered. With interaction 0 macOS refuses
// where it would ask.
int hb_enclave_unwrap(const uint8_t *key, size_t key_size, const uint8_t *sealed, size_t sealed_size,
                      const char *reason, int interaction, uint8_t *plain, size_t *plain_size,
                      char domain[64], int64_t *code) {
    @autoreleasepool {
        CFErrorRef error = NULL;
        LAContext *context = [LAContext new];
        context.interactionNotAllowed = !interaction;
        NSString *shown = [NSString stringWithUTF8String:reason];
        if (shown.length) context.localizedReason = shown;
        NSDictionary *wanted = @{
            (id)kSecAttrKeyType : (id)kSecAttrKeyTypeECSECPrimeRandom,
            (id)kSecAttrKeyClass : (id)kSecAttrKeyClassPrivate,
            (id)kSecAttrTokenID : (id)kSecAttrTokenIDSecureEnclave,
            keyBytes : [NSData dataWithBytes:key length:key_size],
            (id)kSecUseAuthenticationContext : context,
        };
        id private = CFBridgingRelease(
            SecKeyCreateWithData((__bridge CFDataRef)[NSData data], (__bridge CFDictionaryRef)wanted, &error));
        if (!private) return failed(OPEN_KEY, error, domain, code);
        CFDataRef out = SecKeyCreateDecryptedData((__bridge SecKeyRef)private, algorithm(),
                                                  (__bridge CFDataRef)[NSData dataWithBytes:sealed length:sealed_size],
                                                  &error);
        [context invalidate];
        if (!out) return failed(UNSEAL_LINE, error, domain, code);
        BOOL given = give(out, plain, plain_size);
        memset_s((void *)CFDataGetBytePtr(out), (rsize_t)CFDataGetLength(out), 0, (rsize_t)CFDataGetLength(out));
        CFRelease(out);
        return given ? OK : TOO_LARGE;
    }
}

// fsync(2) on macOS leaves the data in the drive's own cache. 0, or the error number.
int hb_full_sync(int descriptor) {
    return fcntl(descriptor, F_FULLFSYNC) == -1 ? errno : 0;
}
