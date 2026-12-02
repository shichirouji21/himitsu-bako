/* Path classification before any data access (Windows; testable on other
 * systems against a mock API with HB_WIN_MOCK). */
#ifndef HIMITSU_BAKO_WINDOWS_RESOLVE_H
#define HIMITSU_BAKO_WINDOWS_RESOLVE_H

#ifdef HB_WIN_MOCK
#include "windows-api-mock.h" /* tests/windows */
#else
#ifndef UNICODE
#define UNICODE
#endif
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <winioctl.h>
#endif

#define HB_PATH_MAX 32768

/* The reparse data layout returned by FSCTL_GET_REPARSE_POINT for symbolic
   links and mount points (REPARSE_DATA_BUFFER, ntifs.h). */
typedef struct {
  ULONG ReparseTag;
  USHORT ReparseDataLength;
  USHORT Reserved;
  union {
    struct {
      USHORT SubstituteNameOffset;
      USHORT SubstituteNameLength;
      USHORT PrintNameOffset;
      USHORT PrintNameLength;
      ULONG Flags;
      WCHAR PathBuffer[1];
    } Symlink;
    struct {
      USHORT SubstituteNameOffset;
      USHORT SubstituteNameLength;
      USHORT PrintNameOffset;
      USHORT PrintNameLength;
      WCHAR PathBuffer[1];
    } MountPoint;
  } u;
} hb_reparse_data;


enum {
  HB_CLS_REGULAR = 0,   /* an existing file (not a directory) */
  HB_CLS_DIRECTORY = 1,
  HB_CLS_OTHER = 2,     /* not a file we resolve: device namespace, pipe or mailslot share, unknown redirect */
  HB_CLS_MISSING = 3,
  HB_CLS_DENIED = 4,
  HB_CLS_ERROR = -1
};

/* Resolve `path` one component at a time without following any redirect
 * implicitly and without opening any data stream. On HB_CLS_REGULAR or
 * HB_CLS_DIRECTORY, `out` (HB_PATH_MAX wide characters) receives the
 * resolved path, whose components are no name-surrogate reparse points,
 * and `*data_reparse` tells whether the final entry itself is a (data)
 * reparse point such as a cloud placeholder. */
int hb_resolve(const wchar_t *path, wchar_t *out, int *data_reparse);

#endif
