/* A minimal stand-in for the Win32 declarations windows-resolve.c uses, so
 * that its call order can be tested on Linux (tests/windows/resolve-test.c).
 * It models no Windows behaviour beyond what that test defines. */
#ifndef HB_WINDOWS_API_MOCK_H
#define HB_WINDOWS_API_MOCK_H
#include <stdint.h>
#include <stddef.h>
#include <wchar.h>

typedef uint32_t DWORD;
typedef uint32_t ULONG;
typedef uint16_t USHORT;
typedef wchar_t WCHAR;
typedef int BOOL;
typedef void *HANDLE;
typedef DWORD *LPDWORD;
typedef void *LPVOID;

#define INVALID_HANDLE_VALUE ((HANDLE)(intptr_t)-1)
#define FILE_READ_ATTRIBUTES 0x0080
#define GENERIC_READ 0x80000000u
#define FILE_SHARE_READ 1
#define FILE_SHARE_WRITE 2
#define FILE_SHARE_DELETE 4
#define OPEN_EXISTING 3
#define FILE_FLAG_BACKUP_SEMANTICS 0x02000000u
#define FILE_FLAG_OPEN_REPARSE_POINT 0x00200000u
#define FILE_ATTRIBUTE_DIRECTORY 0x10
#define FILE_ATTRIBUTE_REPARSE_POINT 0x400
#define FILE_ATTRIBUTE_NORMAL 0x80
#define IO_REPARSE_TAG_SYMLINK 0xA000000Cu
#define IO_REPARSE_TAG_MOUNT_POINT 0xA0000003u
#define IsReparseTagNameSurrogate(t) (((t) & 0x20000000u) != 0)
#define ERROR_FILE_NOT_FOUND 2
#define ERROR_PATH_NOT_FOUND 3
#define ERROR_ACCESS_DENIED 5
#define ERROR_INVALID_NAME 123
#define FSCTL_GET_REPARSE_POINT 0x000900A8u

typedef enum { FileAttributeTagInfo = 9 } FILE_INFO_BY_HANDLE_CLASS;
typedef struct {
  DWORD FileAttributes;
  DWORD ReparseTag;
} FILE_ATTRIBUTE_TAG_INFO;

HANDLE CreateFileW(const WCHAR *path, DWORD access, DWORD share, void *sa, DWORD disposition, DWORD flags, HANDLE tmpl);
BOOL CloseHandle(HANDLE h);
DWORD GetLastError(void);
BOOL GetFileInformationByHandleEx(HANDLE h, FILE_INFO_BY_HANDLE_CLASS cls, void *info, DWORD size);
BOOL DeviceIoControl(HANDLE h, DWORD code, void *in, DWORD in_size, void *out, DWORD out_size, LPDWORD returned, void *ov);
DWORD GetFullPathNameW(const WCHAR *path, DWORD size, WCHAR *out, WCHAR **file_part);
#endif
