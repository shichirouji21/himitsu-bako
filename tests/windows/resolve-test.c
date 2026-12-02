/* Call-order test of cbits/windows-resolve.c against a mock Win32 file
 * system (Linux). The mock follows a symbolic link or junction when a path
 * is opened without FILE_FLAG_OPEN_REPARSE_POINT (in every component but
 * the last always, as Windows does), and counts every open that reaches a
 * named pipe as a connection. The resolver must classify each case without
 * any connection and without opening anything for data.
 *
 *   cc -DHB_WIN_MOCK -I cbits -I tests/windows cbits/windows-resolve.c tests/windows/resolve-test.c
 *
 * This checks the code's own call order and decisions; it says nothing
 * about native Windows behaviour (deferred).
 */
#include "windows-resolve.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <wctype.h>

enum kind { DIR_, FILE_, SYMLINK_, JUNCTION_ };
struct entry {
  const wchar_t *path;
  enum kind kind;
  const wchar_t *target; /* substitute name for links */
  int relative;
};

static const struct entry fs[] = {
    {L"C:\\s", DIR_, 0, 0},
    {L"C:\\s\\f.age", FILE_, 0, 0},
    {L"C:\\s\\l.age", SYMLINK_, L"\\??\\C:\\s\\f.age", 0},
    {L"C:\\s\\r.age", SYMLINK_, L"f.age", 1},
    {L"C:\\s\\p.age", SYMLINK_, L"\\??\\pipe\\hb", 0},
    {L"C:\\s\\u.age", SYMLINK_, L"\\??\\UNC\\server\\pipe\\hb", 0},
    {L"C:\\s\\j", JUNCTION_, L"\\??\\C:\\real", 0},
    {L"C:\\real", DIR_, 0, 0},
    {L"C:\\real\\f.age", FILE_, 0, 0},
    {L"C:\\s\\pj", JUNCTION_, L"\\??\\pipe", 0},
    {L"C:\\s\\a.age", SYMLINK_, L"\\??\\C:\\s\\b.age", 0},
    {L"C:\\s\\b.age", SYMLINK_, L"\\??\\C:\\s\\a.age", 0},
    {L"C:\\s\\d", DIR_, 0, 0},
};

static int connects, data_opens, following_opens;
static DWORD last_error;

struct handle {
  DWORD attrs;
  DWORD tag;
  const struct entry *e;
};

static int ieq(const wchar_t *a, const wchar_t *b) {
  for (; *a && *b; a++, b++)
    if (towlower(*a) != towlower(*b)) return 0;
  return *a == *b;
}

static const struct entry *lookup(const wchar_t *p) {
  size_t i;
  for (i = 0; i < sizeof fs / sizeof fs[0]; i++)
    if (ieq(fs[i].path, p)) return &fs[i];
  return 0;
}

static int is_pipe_path(const wchar_t *p) {
  return wcsncmp(p, L"\\\\.\\pipe\\", 9) == 0 || wcsncmp(p, L"\\??\\pipe\\", 9) == 0 ||
         wcsncmp(p, L"\\\\server\\pipe\\", 14) == 0;
}

/* Where a link's target points, as an ordinary path. */
static void link_target(const struct entry *e, wchar_t *out) {
  if (e->relative) {
    const wchar_t *slash = wcsrchr(e->path, L'\\');
    size_t n = (size_t)(slash - e->path);
    wcsncpy(out, e->path, n);
    out[n] = L'\\';
    wcscpy(out + n + 1, e->target);
  } else if (wcsncmp(e->target, L"\\??\\UNC\\", 8) == 0) {
    wcscpy(out, L"\\\\");
    wcscat(out, e->target + 8);
  } else if (wcsncmp(e->target, L"\\??\\", 4) == 0 && e->target[5] == L':') {
    wcscpy(out, e->target + 4);
  } else {
    wcscpy(out, e->target); /* device namespace: \??\pipe\... */
  }
}

/* Resolve the way Windows does: intermediate links always, the final one
   unless the reparse point itself is requested. Returns the entry or 0. */
static const struct entry *walk(const wchar_t *path, int open_final_reparse, int depth) {
  wchar_t buf[1024], cur[1024];
  size_t i, n;
  if (depth > 50 || is_pipe_path(path)) {
    if (is_pipe_path(path)) connects++;
    return 0;
  }
  wcscpy(buf, path);
  n = wcslen(buf);
  for (i = 3; i <= n; i++) {
    if (i == n || buf[i] == L'\\') {
      const struct entry *e;
      wcsncpy(cur, buf, i);
      cur[i] = 0;
      e = lookup(cur);
      if (!e) return 0;
      if ((e->kind == SYMLINK_ || e->kind == JUNCTION_) && !(i == n && open_final_reparse)) {
        wchar_t t[1024];
        following_opens++;
        link_target(e, t);
        wcscat(t, buf + i);
        return walk(t, open_final_reparse, depth + 1);
      }
      if (i == n) return e;
    }
  }
  return 0;
}

HANDLE CreateFileW(const WCHAR *path, DWORD access, DWORD share, void *sa, DWORD disposition, DWORD flags, HANDLE tmpl) {
  const struct entry *e;
  struct handle *h;
  (void)share, (void)sa, (void)disposition, (void)tmpl;
  if (access & GENERIC_READ) data_opens++;
  e = walk(path, (flags & FILE_FLAG_OPEN_REPARSE_POINT) != 0, 0);
  if (!e) {
    last_error = ERROR_FILE_NOT_FOUND;
    return INVALID_HANDLE_VALUE;
  }
  h = malloc(sizeof *h);
  h->e = e;
  h->attrs = e->kind == FILE_ ? FILE_ATTRIBUTE_NORMAL : e->kind == DIR_ ? FILE_ATTRIBUTE_DIRECTORY
             : e->kind == JUNCTION_ ? (FILE_ATTRIBUTE_DIRECTORY | FILE_ATTRIBUTE_REPARSE_POINT) : FILE_ATTRIBUTE_REPARSE_POINT;
  h->tag = e->kind == SYMLINK_ ? IO_REPARSE_TAG_SYMLINK : e->kind == JUNCTION_ ? IO_REPARSE_TAG_MOUNT_POINT : 0;
  return h;
}

BOOL CloseHandle(HANDLE h) {
  free(h);
  return 1;
}
DWORD GetLastError(void) { return last_error; }

BOOL GetFileInformationByHandleEx(HANDLE h, FILE_INFO_BY_HANDLE_CLASS cls, void *info, DWORD size) {
  FILE_ATTRIBUTE_TAG_INFO *ti = info;
  (void)cls, (void)size;
  ti->FileAttributes = ((struct handle *)h)->attrs;
  ti->ReparseTag = ((struct handle *)h)->tag;
  return 1;
}

BOOL DeviceIoControl(HANDLE h, DWORD code, void *in, DWORD in_size, void *out, DWORD out_size, LPDWORD returned, void *ov) {
  const struct entry *e = ((struct handle *)h)->e;
  hb_reparse_data *rd = out;
  size_t len = wcslen(e->target);
  (void)code, (void)in, (void)in_size, (void)out_size, (void)ov;
  memset(rd, 0, 64);
  rd->ReparseTag = e->kind == SYMLINK_ ? IO_REPARSE_TAG_SYMLINK : IO_REPARSE_TAG_MOUNT_POINT;
  if (e->kind == SYMLINK_) {
    rd->u.Symlink.SubstituteNameLength = (USHORT)(len * sizeof(WCHAR));
    rd->u.Symlink.Flags = e->relative ? 1 : 0;
    wmemcpy(rd->u.Symlink.PathBuffer, e->target, len);
  } else {
    rd->u.MountPoint.SubstituteNameLength = (USHORT)(len * sizeof(WCHAR));
    wmemcpy(rd->u.MountPoint.PathBuffer, e->target, len);
  }
  *returned = 64;
  return 1;
}

/* Lexical normalization only (as GetFullPathNameW for absolute input). */
DWORD GetFullPathNameW(const WCHAR *path, DWORD size, WCHAR *out, WCHAR **file_part) {
  wchar_t parts[64][256];
  size_t np = 0, i, start;
  wchar_t prefix[16] = L"";
  const wchar_t *p = path;
  (void)size, (void)file_part;
  if (wcsncmp(p, L"\\\\?\\", 4) == 0 || wcsncmp(p, L"\\\\.\\", 4) == 0) { /* device paths are kept */
    wcscpy(out, path);
    return (DWORD)wcslen(out);
  }
  if (p[0] == L'\\' && p[1] == L'\\') {
    wcscpy(prefix, L"\\\\");
    p += 2;
  } else if (p[1] == L':') {
    wcsncpy(prefix, p, 2);
    prefix[2] = 0;
    p += 2;
  } else if (p[0] != L'\\') {
    /* Relative input: the current directory is C:\cwd. */
    static wchar_t joined[1024];
    wcscpy(joined, L"C:\\cwd\\");
    wcscat(joined, p);
    return GetFullPathNameW(joined, size, out, file_part);
  }
  start = 0;
  for (i = 0;; i++) {
    if (p[i] == 0 || p[i] == L'\\' || p[i] == L'/') {
      size_t len = i - start;
      if (len == 2 && p[start] == L'.' && p[start + 1] == L'.') {
        if (np) np--;
      } else if (len && !(len == 1 && p[start] == L'.')) {
        wcsncpy(parts[np], p + start, len);
        parts[np][len] = 0;
        np++;
      }
      if (p[i] == 0) break;
      start = i + 1;
    }
  }
  wcscpy(out, prefix);
  if (prefix[0] != L'\\') wcscat(out, L"\\");
  for (i = 0; i < np; i++) {
    wcscat(out, parts[i]);
    if (i + 1 < np) wcscat(out, L"\\");
  }
  return (DWORD)wcslen(out);
}

static int failures;
static void expect(const wchar_t *path, int want, const wchar_t *want_path) {
  wchar_t out[HB_PATH_MAX];
  int dr = 0, got;
  connects = data_opens = following_opens = 0;
  out[0] = 0;
  got = hb_resolve(path, out, &dr);
  int ok = got == want && connects == 0 && data_opens == 0 && following_opens == 0 &&
           (want_path == 0 || wcscmp(out, want_path) == 0);
  printf("%s %ls -> %d%s%ls (connects=%d data_opens=%d following_opens=%d)\n", ok ? "PASS" : "FAIL", path, got,
         want_path ? " " : "", want_path ? out : L"", connects, data_opens, following_opens);
  if (!ok) failures++;
}

int main(void) {
  /* Positive control: the mock models the hazard. Opening the link to the
     pipe for data, the way the old read helper did, connects. */
  connects = 0;
  HANDLE h = CreateFileW(L"C:\\s\\p.age", GENERIC_READ, 0, 0, OPEN_EXISTING, 0, 0);
  printf("%s control: a following data open of C:\\s\\p.age connects to the pipe (connects=%d)\n",
         connects == 1 ? "PASS" : "FAIL", connects);
  if (connects != 1) failures++;
  if (h != INVALID_HANDLE_VALUE) CloseHandle(h);

  expect(L"C:\\s\\f.age", HB_CLS_REGULAR, L"C:\\s\\f.age");
  expect(L"\\\\?\\C:\\s\\f.age", HB_CLS_REGULAR, L"C:\\s\\f.age");
  expect(L"C:\\s\\l.age", HB_CLS_REGULAR, L"C:\\s\\f.age");
  expect(L"C:\\s\\r.age", HB_CLS_REGULAR, L"C:\\s\\f.age");
  expect(L"C:\\s\\j\\f.age", HB_CLS_REGULAR, L"C:\\real\\f.age");
  expect(L"C:\\s\\d", HB_CLS_DIRECTORY, L"C:\\s\\d");
  expect(L"C:\\s\\none.age", HB_CLS_MISSING, 0);
  expect(L"C:\\s\\f.age\\x", HB_CLS_MISSING, 0);
  expect(L"C:\\s\\p.age", HB_CLS_OTHER, 0);
  expect(L"C:\\s\\u.age", HB_CLS_OTHER, 0);
  expect(L"C:\\s\\pj\\hb", HB_CLS_OTHER, 0);
  expect(L"\\\\.\\pipe\\hb", HB_CLS_OTHER, 0);
  expect(L"\\\\server\\pipe\\hb", HB_CLS_OTHER, 0);
  expect(L"C:\\s\\a.age", HB_CLS_ERROR, 0);
  printf("%s\n", failures ? "FAILED" : "ALL PASSED");
  return failures != 0;
}
