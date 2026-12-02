/* Classification of a path before any data access (Windows read boundary).
 *
 * CreateFileW connects to a listening named pipe when it opens one, so no
 * data open may happen before the object is known to be a file. A path is
 * therefore resolved one component at a time. Each component is opened
 * with FILE_READ_ATTRIBUTES and FILE_FLAG_OPEN_REPARSE_POINT ("Normal
 * reparse point processing will not occur; CreateFile will attempt to open
 * the reparse point"), so nothing is opened through a redirect. A
 * name-surrogate reparse point (symbolic link, junction) is followed by
 * reading its target with FSCTL_GET_REPARSE_POINT and resolving that path
 * the same way. Only drive-letter paths and ordinary UNC shares are
 * resolved: device namespaces (\\.\, \\?\ other than drive and UNC forms,
 * \??\ targets other than drive and UNC), volume GUID paths and the pipe and
 * mailslot shares are classified as "other" and never opened.
 *
 * Native behaviour is unverified (Linux test runs only); the call order is
 * tested against a mock API (tests/windows/resolve-test.c).
 */
#include "windows-resolve.h"

#include <stdlib.h>
#include <string.h>
#include <wchar.h>
#include <wctype.h>

#define SHARE_ALL_R (FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE)
#define HB_MAX_REDIRECTS 40

#define HB_SYMLINK_FLAG_RELATIVE 1

static int is_sep(wchar_t c) { return c == L'\\' || c == L'/'; }

static int ieq(const wchar_t *a, size_t n, const wchar_t *b) {
  size_t i;
  for (i = 0; i < n; i++)
    if (b[i] == 0 || towlower(a[i]) != towlower(b[i])) return 0;
  return b[n] == 0;
}

/* Bring a full path to "X:\..." or "\\server\share\..." form in place and
 * return the length of its root, or -1 when the form is not resolved. */
static long normalize_root(wchar_t *p) {
  size_t n, i;
  for (i = 0; p[i]; i++)
    if (p[i] == L'/') p[i] = L'\\';
  n = wcslen(p);
  if (n >= 8 && wcsncmp(p, L"\\\\?\\UNC\\", 8) == 0) {
    memmove(p + 2, p + 8, (n - 8 + 1) * sizeof(wchar_t));
    n -= 6;
  } else if (n >= 7 && wcsncmp(p, L"\\\\?\\", 4) == 0 && iswalpha(p[4]) && p[5] == L':' && p[6] == L'\\') {
    memmove(p, p + 4, (n - 4 + 1) * sizeof(wchar_t));
    n -= 4;
  }
  if (n >= 3 && iswalpha(p[0]) && p[1] == L':' && p[2] == L'\\') return 3;
  if (n >= 3 && p[0] == L'\\' && p[1] == L'\\' && p[2] != L'.' && p[2] != L'?') {
    size_t s = 2, e, sh, she;
    for (e = s; e < n && p[e] != L'\\'; e++) {}
    if (e == s || e >= n) return -1;
    sh = e + 1;
    for (she = sh; she < n && p[she] != L'\\'; she++) {}
    if (she == sh) return -1;
    if (ieq(p + sh, she - sh, L"pipe") || ieq(p + sh, she - sh, L"mailslot")) return -1;
    return (long)(she < n ? she + 1 : she);
  }
  return -1;
}

/* An absolute reparse target as a path: only "\??\X:\..." (a drive) and
   "\??\UNC\server\share..." are accepted; any other namespace (pipes,
   devices, volume GUIDs) is not resolved (-1). */
static int target_path(const wchar_t *t, size_t len, wchar_t *out, size_t cap) {
  if (len < 4 || wcsncmp(t, L"\\??\\", 4) != 0) return -1;
  t += 4;
  len -= 4;
  if (len >= 4 && wcsncmp(t, L"UNC\\", 4) == 0) {
    if (len - 4 + 3 > cap) return -1;
    out[0] = L'\\';
    out[1] = L'\\';
    wcsncpy(out + 2, t + 4, len - 4);
    out[len - 4 + 2] = 0;
    return 0;
  }
  if (len < 3 || !iswalpha(t[0]) || t[1] != L':' || t[2] != L'\\') return -1;
  if (len + 1 > cap) return -1;
  wcsncpy(out, t, len);
  out[len] = 0;
  return 0;
}

/* Working buffers, one allocation per call (calls may run concurrently). */
typedef struct {
  wchar_t cur[HB_PATH_MAX];
  wchar_t next[HB_PATH_MAX];
  wchar_t tgt[HB_PATH_MAX];
  unsigned char buf[16 * 1024];
} hb_resolve_ctx;

static int resolve_in(hb_resolve_ctx *ctx, const wchar_t *path, wchar_t *out, int *data_reparse);

int hb_resolve(const wchar_t *path, wchar_t *out, int *data_reparse) {
  hb_resolve_ctx *ctx = (hb_resolve_ctx *)malloc(sizeof *ctx);
  int r;
  if (!ctx) return HB_CLS_ERROR;
  r = resolve_in(ctx, path, out, data_reparse);
  free(ctx);
  return r;
}

static int resolve_in(hb_resolve_ctx *ctx, const wchar_t *path, wchar_t *out, int *data_reparse) {
  wchar_t *cur = ctx->cur, *next = ctx->next, *tgt = ctx->tgt;
  unsigned char *buf = ctx->buf;
  int redirects = 0;
  size_t n, start;
  long root;
  if (!GetFullPathNameW(path, HB_PATH_MAX, cur, NULL)) return HB_CLS_ERROR;
  root = normalize_root(cur);
  if (root < 0) return HB_CLS_OTHER;
  n = wcslen(cur);
  start = (size_t)root;
  for (;;) {
    size_t end, rest;
    wchar_t saved;
    HANDLE h;
    FILE_ATTRIBUTE_TAG_INFO ti;
    int last;
    while (start < n && is_sep(cur[start])) start++;
    if (start >= n) {
      wcscpy(out, cur);
      *data_reparse = 0;
      return HB_CLS_DIRECTORY; /* the root itself */
    }
    for (end = start; end < n && !is_sep(cur[end]); end++) {}
    for (rest = end; rest < n && is_sep(cur[rest]); rest++) {}
    last = rest >= n;
    saved = cur[end];
    cur[end] = 0;
    h = CreateFileW(cur, FILE_READ_ATTRIBUTES, SHARE_ALL_R, NULL, OPEN_EXISTING,
                    FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OPEN_REPARSE_POINT, NULL);
    if (h == INVALID_HANDLE_VALUE) {
      DWORD e = GetLastError();
      cur[end] = saved;
      if (e == ERROR_FILE_NOT_FOUND || e == ERROR_PATH_NOT_FOUND || e == ERROR_INVALID_NAME) return HB_CLS_MISSING;
      if (e == ERROR_ACCESS_DENIED) return HB_CLS_DENIED;
      return HB_CLS_ERROR;
    }
    if (!GetFileInformationByHandleEx(h, FileAttributeTagInfo, &ti, sizeof ti)) {
      CloseHandle(h);
      cur[end] = saved;
      return HB_CLS_ERROR;
    }
    if ((ti.FileAttributes & FILE_ATTRIBUTE_REPARSE_POINT) && IsReparseTagNameSurrogate(ti.ReparseTag)) {
      DWORD got = 0;
      hb_reparse_data *rd = (hb_reparse_data *)buf;
      const WCHAR *name;
      size_t name_len;
      int relative = 0;
      if (ti.ReparseTag != IO_REPARSE_TAG_SYMLINK && ti.ReparseTag != IO_REPARSE_TAG_MOUNT_POINT) {
        CloseHandle(h);
        cur[end] = saved;
        return HB_CLS_OTHER;
      }
      if (!DeviceIoControl(h, FSCTL_GET_REPARSE_POINT, NULL, 0, buf, sizeof ctx->buf, &got, NULL)) {
        CloseHandle(h);
        cur[end] = saved;
        return HB_CLS_ERROR;
      }
      CloseHandle(h);
      if (rd->ReparseTag == IO_REPARSE_TAG_SYMLINK) {
        name = rd->u.Symlink.PathBuffer + rd->u.Symlink.SubstituteNameOffset / sizeof(WCHAR);
        name_len = rd->u.Symlink.SubstituteNameLength / sizeof(WCHAR);
        relative = (rd->u.Symlink.Flags & HB_SYMLINK_FLAG_RELATIVE) != 0;
      } else {
        name = rd->u.MountPoint.PathBuffer + rd->u.MountPoint.SubstituteNameOffset / sizeof(WCHAR);
        name_len = rd->u.MountPoint.SubstituteNameLength / sizeof(WCHAR);
      }
      if (relative) {
        /* Relative to the directory holding the link. */
        size_t dir = start;
        while (dir > 0 && is_sep(cur[dir - 1])) dir--;
        if (dir + 1 + name_len + 1 > HB_PATH_MAX) { cur[end] = saved; return HB_CLS_ERROR; }
        wcsncpy(next, cur, dir);
        next[dir] = L'\\';
        wcsncpy(next + dir + 1, (const wchar_t *)name, name_len);
        next[dir + 1 + name_len] = 0;
      } else if (target_path((const wchar_t *)name, name_len, next, HB_PATH_MAX)) {
        cur[end] = saved;
        return HB_CLS_OTHER;
      }
      cur[end] = saved;
      if (wcslen(next) + (n - end) + 1 > HB_PATH_MAX) return HB_CLS_ERROR;
      wcscat(next, cur + end);
      if (++redirects > HB_MAX_REDIRECTS) return HB_CLS_ERROR;
      if (!GetFullPathNameW(next, HB_PATH_MAX, tgt, NULL)) return HB_CLS_ERROR;
      wcscpy(cur, tgt);
      root = normalize_root(cur);
      if (root < 0) return HB_CLS_OTHER;
      n = wcslen(cur);
      start = (size_t)root;
      continue;
    }
    CloseHandle(h);
    cur[end] = saved;
    if (!last) {
      if (!(ti.FileAttributes & FILE_ATTRIBUTE_DIRECTORY)) return HB_CLS_MISSING;
      start = rest;
      continue;
    }
    cur[end] = 0; /* drop trailing separators */
    wcscpy(out, cur);
    *data_reparse = (ti.FileAttributes & FILE_ATTRIBUTE_REPARSE_POINT) != 0;
    return (ti.FileAttributes & FILE_ATTRIBUTE_DIRECTORY) ? HB_CLS_DIRECTORY : HB_CLS_REGULAR;
  }
}
