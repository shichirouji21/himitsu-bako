/* Windows file-system primitives for himitsu-bako (Platform.Windows).
 *
 * Privacy follows the convention OpenSSH for Windows applies to private
 * keys: the object is owned by the current user and every allow entry of
 * its DACL names the current user, SYSTEM or the Administrators group.
 * Native behaviour of this file has not been verified by this project's
 * test runs (Linux only); it is compile-checked with mingw-w64.
 */
#ifndef UNICODE
#define UNICODE
#endif
#ifndef _UNICODE
#define _UNICODE
#endif
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <aclapi.h>
#include <sddl.h>
#include <bcrypt.h>
#include <io.h>
#include <fcntl.h>
#include <stdint.h>

#include "himitsu-bako-windows.h"
#include "windows-resolve.h"

#include <stdlib.h>

#define SHARE_ALL (FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE)

/* The current user's SID, copied into a caller buffer. */
static int current_user(BYTE *buf, DWORD size) {
  HANDLE token;
  BYTE info[512];
  DWORD len = 0;
  if (!OpenProcessToken(GetCurrentProcess(), TOKEN_QUERY, &token)) return -1;
  BOOL ok = GetTokenInformation(token, TokenUser, info, sizeof info, &len);
  CloseHandle(token);
  if (!ok) return -1;
  PSID sid = ((TOKEN_USER *)info)->User.Sid;
  if (!CopySid(size, (PSID)buf, sid)) return -1;
  return 0;
}

static int well_known(WELL_KNOWN_SID_TYPE type, BYTE *buf, DWORD size) {
  DWORD n = size;
  return CreateWellKnownSid(type, NULL, (PSID)buf, &n) ? 0 : -1;
}

static int is_missing_error(DWORD e) {
  return e == ERROR_FILE_NOT_FOUND || e == ERROR_PATH_NOT_FOUND || e == ERROR_INVALID_NAME;
}

static void fill_id(const BY_HANDLE_FILE_INFORMATION *info, unsigned long long *out) {
  out[0] = info->dwVolumeSerialNumber;
  out[1] = ((unsigned long long)info->nFileIndexHigh << 32) | info->nFileIndexLow;
  out[2] = ((unsigned long long)info->ftLastWriteTime.dwHighDateTime << 32) | info->ftLastWriteTime.dwLowDateTime;
}

/* Open the object a path resolves to for attribute queries only, after
   hb_resolve has established what it is; *cls receives the class. The
   handle is opened on the resolved path with FILE_FLAG_OPEN_REPARSE_POINT
   unless the final entry is a data reparse point (such as a cloud file),
   so no redirect is followed here either. */
static HANDLE open_resolved_attributes(const wchar_t *path, int *cls) {
  wchar_t *resolved = (wchar_t *)malloc(HB_PATH_MAX * sizeof(wchar_t));
  int data_reparse = 0;
  HANDLE h = INVALID_HANDLE_VALUE;
  if (!resolved) {
    *cls = HB_CLS_ERROR;
    return h;
  }
  *cls = hb_resolve(path, resolved, &data_reparse);
  if (*cls == HB_CLS_REGULAR || *cls == HB_CLS_DIRECTORY) {
    h = CreateFileW(resolved, FILE_READ_ATTRIBUTES, SHARE_ALL, NULL, OPEN_EXISTING,
                    FILE_FLAG_BACKUP_SEMANTICS | (data_reparse ? 0 : FILE_FLAG_OPEN_REPARSE_POINT), NULL);
    if (h == INVALID_HANDLE_VALUE) *cls = is_missing_error(GetLastError()) ? HB_CLS_MISSING : HB_CLS_ERROR;
  }
  free(resolved);
  return h;
}

int hb_win_kind(const wchar_t *path, int follow) {
  if (follow) {
    /* Classified without opening anything through a redirect. */
    int cls;
    HANDLE r = open_resolved_attributes(path, &cls);
    if (r != INVALID_HANDLE_VALUE) CloseHandle(r);
    switch (cls) {
      case HB_CLS_REGULAR: return HB_KIND_REGULAR;
      case HB_CLS_DIRECTORY: return HB_KIND_DIRECTORY;
      case HB_CLS_OTHER: return HB_KIND_OTHER;
      case HB_CLS_MISSING: return HB_KIND_MISSING;
      default: return HB_KIND_ERROR;
    }
  }
  DWORD flags = FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OPEN_REPARSE_POINT;
  HANDLE h = CreateFileW(path, FILE_READ_ATTRIBUTES, SHARE_ALL, NULL, OPEN_EXISTING, flags, NULL);
  if (h == INVALID_HANDLE_VALUE) {
    DWORD e = GetLastError();
    return is_missing_error(e) ? HB_KIND_MISSING : HB_KIND_ERROR;
  }
  BY_HANDLE_FILE_INFORMATION info;
  DWORD type = GetFileType(h);
  BOOL ok = GetFileInformationByHandle(h, &info);
  CloseHandle(h);
  if (!ok) return HB_KIND_ERROR;
  if (info.dwFileAttributes & FILE_ATTRIBUTE_REPARSE_POINT) return HB_KIND_LINK;
  if (info.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY) return HB_KIND_DIRECTORY;
  if (type != FILE_TYPE_DISK) return HB_KIND_OTHER;
  return HB_KIND_REGULAR;
}

int hb_win_object_id(const wchar_t *path, unsigned long long *out) {
  int cls;
  HANDLE h = open_resolved_attributes(path, &cls);
  if (h == INVALID_HANDLE_VALUE) return cls == HB_CLS_MISSING ? 1 : -1;
  BY_HANDLE_FILE_INFORMATION info;
  BOOL ok = GetFileInformationByHandle(h, &info);
  CloseHandle(h);
  if (!ok) return -1;
  fill_id(&info, out);
  return 0;
}

/* Like hb_win_object_id, but for the entry itself: a reparse point
   (symbolic link, junction) is identified, not followed. */
int hb_win_entry_id(const wchar_t *path, unsigned long long *out) {
  HANDLE h = CreateFileW(path, FILE_READ_ATTRIBUTES, SHARE_ALL, NULL, OPEN_EXISTING,
                         FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OPEN_REPARSE_POINT, NULL);
  if (h == INVALID_HANDLE_VALUE) return is_missing_error(GetLastError()) ? 1 : -1;
  BY_HANDLE_FILE_INFORMATION info;
  BOOL ok = GetFileInformationByHandle(h, &info);
  CloseHandle(h);
  if (!ok) return -1;
  fill_id(&info, out);
  return 0;
}

/* The common read boundary: the path is classified first (hb_resolve opens
   no data stream and follows no redirect implicitly); only a regular file
   is then opened for reading, on its resolved path. The handle is checked
   again (a disk file, not a directory, not a name-surrogate reparse point)
   in case the entry changed in between. */
int hb_win_open_read(const wchar_t *path, unsigned long long *out) {
  wchar_t *resolved = (wchar_t *)malloc(HB_PATH_MAX * sizeof(wchar_t));
  int data_reparse = 0, cls;
  if (!resolved) return HB_OPEN_ERROR;
  cls = hb_resolve(path, resolved, &data_reparse);
  if (cls != HB_CLS_REGULAR) {
    free(resolved);
    switch (cls) {
      case HB_CLS_MISSING:
      case HB_CLS_DENIED: return HB_OPEN_UNAVAILABLE;
      case HB_CLS_DIRECTORY:
      case HB_CLS_OTHER: return HB_OPEN_NOT_REGULAR;
      default: return HB_OPEN_ERROR;
    }
  }
  HANDLE h = CreateFileW(resolved, GENERIC_READ, SHARE_ALL, NULL, OPEN_EXISTING,
                         FILE_ATTRIBUTE_NORMAL | (data_reparse ? 0 : FILE_FLAG_OPEN_REPARSE_POINT), NULL);
  free(resolved);
  if (h == INVALID_HANDLE_VALUE) {
    DWORD e = GetLastError();
    if (is_missing_error(e) || e == ERROR_ACCESS_DENIED || e == ERROR_CANT_RESOLVE_FILENAME) return HB_OPEN_UNAVAILABLE;
    return HB_OPEN_ERROR;
  }
  BY_HANDLE_FILE_INFORMATION info;
  FILE_ATTRIBUTE_TAG_INFO ti;
  if (GetFileType(h) != FILE_TYPE_DISK || !GetFileInformationByHandle(h, &info) ||
      (info.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY) ||
      !GetFileInformationByHandleEx(h, FileAttributeTagInfo, &ti, sizeof ti) ||
      ((ti.FileAttributes & FILE_ATTRIBUTE_REPARSE_POINT) && IsReparseTagNameSurrogate(ti.ReparseTag))) {
    CloseHandle(h);
    return HB_OPEN_NOT_REGULAR;
  }
  fill_id(&info, out);
  int fd = _open_osfhandle((intptr_t)h, _O_RDONLY | _O_BINARY);
  if (fd < 0) {
    CloseHandle(h);
    return HB_OPEN_ERROR;
  }
  return fd;
}

int hb_win_private(const wchar_t *path) {
  BYTE user[SECURITY_MAX_SID_SIZE], system[SECURITY_MAX_SID_SIZE], admins[SECURITY_MAX_SID_SIZE];
  if (current_user(user, sizeof user) || well_known(WinLocalSystemSid, system, sizeof system) ||
      well_known(WinBuiltinAdministratorsSid, admins, sizeof admins))
    return HB_PRIVACY_UNVERIFIABLE;
  PSID owner = NULL;
  PACL dacl = NULL;
  PSECURITY_DESCRIPTOR sd = NULL;
  if (GetNamedSecurityInfoW(path, SE_FILE_OBJECT, OWNER_SECURITY_INFORMATION | DACL_SECURITY_INFORMATION,
                            &owner, NULL, &dacl, NULL, &sd) != ERROR_SUCCESS)
    return HB_PRIVACY_UNVERIFIABLE;
  int result = HB_PRIVACY_PRIVATE;
  if (owner == NULL || !EqualSid(owner, (PSID)user)) result = HB_PRIVACY_NOT_OWNED;
  /* A NULL DACL grants everyone full access. */
  if (result == HB_PRIVACY_PRIVATE && dacl == NULL) result = HB_PRIVACY_SHARED;
  for (DWORD i = 0; result == HB_PRIVACY_PRIVATE && i < dacl->AceCount; i++) {
    ACE_HEADER *ace;
    if (!GetAce(dacl, i, (LPVOID *)&ace)) {
      result = HB_PRIVACY_UNVERIFIABLE;
      break;
    }
    if (ace->AceType == ACCESS_DENIED_ACE_TYPE || ace->AceType == SYSTEM_AUDIT_ACE_TYPE) continue;
    if (ace->AceType != ACCESS_ALLOWED_ACE_TYPE) {
      /* Object or callback entries cannot be judged here: not private. */
      result = HB_PRIVACY_UNVERIFIABLE;
      break;
    }
    PSID sid = (PSID)&((ACCESS_ALLOWED_ACE *)ace)->SidStart;
    if (!EqualSid(sid, (PSID)user) && !EqualSid(sid, (PSID)system) && !EqualSid(sid, (PSID)admins))
      result = HB_PRIVACY_SHARED;
  }
  LocalFree(sd);
  return result;
}

/* A protected DACL: full control for the user, SYSTEM and Administrators,
   inherited by new children. Caller frees with LocalFree. */
static PACL private_acl(void) {
  BYTE user[SECURITY_MAX_SID_SIZE], system[SECURITY_MAX_SID_SIZE], admins[SECURITY_MAX_SID_SIZE];
  if (current_user(user, sizeof user) || well_known(WinLocalSystemSid, system, sizeof system) ||
      well_known(WinBuiltinAdministratorsSid, admins, sizeof admins))
    return NULL;
  PSID sids[3] = {(PSID)user, (PSID)system, (PSID)admins};
  EXPLICIT_ACCESSW ea[3];
  ZeroMemory(ea, sizeof ea);
  for (int i = 0; i < 3; i++) {
    ea[i].grfAccessPermissions = GENERIC_ALL;
    ea[i].grfAccessMode = SET_ACCESS;
    ea[i].grfInheritance = SUB_CONTAINERS_AND_OBJECTS_INHERIT;
    ea[i].Trustee.TrusteeForm = TRUSTEE_IS_SID;
    ea[i].Trustee.ptstrName = (LPWSTR)sids[i];
  }
  PACL acl = NULL;
  if (SetEntriesInAclW(3, ea, NULL, &acl) != ERROR_SUCCESS) return NULL;
  return acl;
}

static int private_attributes(SECURITY_ATTRIBUTES *sa, SECURITY_DESCRIPTOR *sd, PACL *acl) {
  *acl = private_acl();
  if (*acl == NULL) return -1;
  if (!InitializeSecurityDescriptor(sd, SECURITY_DESCRIPTOR_REVISION) ||
      !SetSecurityDescriptorDacl(sd, TRUE, *acl, FALSE) ||
      !SetSecurityDescriptorControl(sd, SE_DACL_PROTECTED, SE_DACL_PROTECTED)) {
    LocalFree(*acl);
    return -1;
  }
  sa->nLength = sizeof *sa;
  sa->lpSecurityDescriptor = sd;
  sa->bInheritHandle = FALSE;
  return 0;
}

int hb_win_harden_directory(const wchar_t *path) {
  HANDLE h = CreateFileW(path, READ_CONTROL | WRITE_DAC, SHARE_ALL, NULL, OPEN_EXISTING,
                         FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OPEN_REPARSE_POINT, NULL);
  if (h == INVALID_HANDLE_VALUE) return -1;
  BY_HANDLE_FILE_INFORMATION info;
  if (!GetFileInformationByHandle(h, &info) || (info.dwFileAttributes & FILE_ATTRIBUTE_REPARSE_POINT) ||
      !(info.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY)) {
    CloseHandle(h);
    return -1;
  }
  /* Only an ordinary directory the user owns is tightened. */
  BYTE user[SECURITY_MAX_SID_SIZE];
  PSID owner = NULL;
  PSECURITY_DESCRIPTOR sd = NULL;
  if (current_user(user, sizeof user) ||
      GetSecurityInfo(h, SE_FILE_OBJECT, OWNER_SECURITY_INFORMATION, &owner, NULL, NULL, NULL, &sd) != ERROR_SUCCESS) {
    CloseHandle(h);
    return -1;
  }
  BOOL owned = owner != NULL && EqualSid(owner, (PSID)user);
  LocalFree(sd);
  if (!owned) {
    CloseHandle(h);
    return -1;
  }
  PACL acl = private_acl();
  if (acl == NULL) {
    CloseHandle(h);
    return -1;
  }
  DWORD rc = SetSecurityInfo(h, SE_FILE_OBJECT, DACL_SECURITY_INFORMATION | PROTECTED_DACL_SECURITY_INFORMATION,
                             NULL, NULL, acl, NULL);
  LocalFree(acl);
  CloseHandle(h);
  return rc == ERROR_SUCCESS ? 0 : -1;
}

int hb_win_create_private_directory(const wchar_t *path) {
  SECURITY_ATTRIBUTES sa;
  SECURITY_DESCRIPTOR sd;
  PACL acl;
  if (private_attributes(&sa, &sd, &acl)) return -1;
  BOOL ok = CreateDirectoryW(path, &sa);
  LocalFree(acl);
  return ok ? 0 : -1;
}

int hb_win_create_stage(const wchar_t *path, unsigned long long *id) {
  SECURITY_ATTRIBUTES sa;
  SECURITY_DESCRIPTOR sd;
  PACL acl;
  if (private_attributes(&sa, &sd, &acl)) return -1;
  /* CREATE_NEW never opens an existing entry, link or not. */
  HANDLE h = CreateFileW(path, GENERIC_WRITE, 0, &sa, CREATE_NEW, FILE_ATTRIBUTE_NORMAL, NULL);
  LocalFree(acl);
  if (h == INVALID_HANDLE_VALUE) return -1;
  BY_HANDLE_FILE_INFORMATION info;
  if (!GetFileInformationByHandle(h, &info)) {
    CloseHandle(h);
    DeleteFileW(path);
    return -1;
  }
  id[0] = info.dwVolumeSerialNumber;
  id[1] = ((unsigned long long)info.nFileIndexHigh << 32) | info.nFileIndexLow;
  int fd = _open_osfhandle((intptr_t)h, _O_WRONLY | _O_BINARY);
  if (fd < 0) {
    CloseHandle(h);
    DeleteFileW(path);
    return -1;
  }
  return fd;
}

int hb_win_is_file(const wchar_t *path, const unsigned long long *id) {
  HANDLE h = CreateFileW(path, FILE_READ_ATTRIBUTES, SHARE_ALL, NULL, OPEN_EXISTING,
                         FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OPEN_REPARSE_POINT, NULL);
  if (h == INVALID_HANDLE_VALUE) return 0;
  BY_HANDLE_FILE_INFORMATION info;
  BOOL ok = GetFileInformationByHandle(h, &info);
  CloseHandle(h);
  if (!ok || (info.dwFileAttributes & (FILE_ATTRIBUTE_REPARSE_POINT | FILE_ATTRIBUTE_DIRECTORY))) return 0;
  unsigned long long index = ((unsigned long long)info.nFileIndexHigh << 32) | info.nFileIndexLow;
  return info.dwVolumeSerialNumber == id[0] && index == id[1];
}

int hb_win_move(const wchar_t *source, const wchar_t *target, int replace) {
  DWORD flags = MOVEFILE_WRITE_THROUGH | (replace ? MOVEFILE_REPLACE_EXISTING : 0);
  if (MoveFileExW(source, target, flags)) return 0;
  DWORD e = GetLastError();
  if (!replace && (e == ERROR_ALREADY_EXISTS || e == ERROR_FILE_EXISTS)) return 1;
  return -1;
}

int hb_win_delete(const wchar_t *path) {
  return DeleteFileW(path) ? 0 : -1;
}

int hb_win_flush(int fd) {
  HANDLE h = (HANDLE)_get_osfhandle(fd);
  if (h == INVALID_HANDLE_VALUE) return -1;
  return FlushFileBuffers(h) ? 0 : -1;
}

intptr_t hb_win_lock(const wchar_t *lock_path, int wait_ms) {
  SECURITY_ATTRIBUTES sa;
  SECURITY_DESCRIPTOR sd;
  PACL acl;
  if (private_attributes(&sa, &sd, &acl)) return -1;
  HANDLE h = CreateFileW(lock_path, GENERIC_READ | GENERIC_WRITE, FILE_SHARE_READ | FILE_SHARE_WRITE, &sa,
                         OPEN_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
  LocalFree(acl);
  if (h == INVALID_HANDLE_VALUE) return -1;
  for (int waited = 0;; waited += 20) {
    OVERLAPPED ov;
    ZeroMemory(&ov, sizeof ov);
    if (LockFileEx(h, LOCKFILE_EXCLUSIVE_LOCK | LOCKFILE_FAIL_IMMEDIATELY, 0, 1, 0, &ov)) return (intptr_t)h;
    if (GetLastError() != ERROR_LOCK_VIOLATION || waited >= wait_ms) break;
    Sleep(20);
  }
  CloseHandle(h);
  return 0;
}

void hb_win_unlock(intptr_t lock) {
  if (lock > 0) CloseHandle((HANDLE)lock);
}

int hb_win_random(unsigned char *buffer, int length) {
  return BCRYPT_SUCCESS(BCryptGenRandom(NULL, buffer, (ULONG)length, BCRYPT_USE_SYSTEM_PREFERRED_RNG)) ? 0 : -1;
}
