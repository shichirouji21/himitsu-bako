#ifndef HIMITSU_BAKO_WINDOWS_H
#define HIMITSU_BAKO_WINDOWS_H

#include <stdint.h>
#include <wchar.h>

#define HB_KIND_MISSING 0
#define HB_KIND_REGULAR 1
#define HB_KIND_DIRECTORY 2
#define HB_KIND_LINK 3
#define HB_KIND_OTHER 4
#define HB_KIND_ERROR (-1)

#define HB_OPEN_ERROR (-1)
#define HB_OPEN_NOT_REGULAR (-2)
#define HB_OPEN_UNAVAILABLE (-3)

#define HB_PRIVACY_PRIVATE 1
#define HB_PRIVACY_SHARED 0
#define HB_PRIVACY_NOT_OWNED 2
#define HB_PRIVACY_UNVERIFIABLE (-1)

int hb_win_kind(const wchar_t *path, int follow);
int hb_win_object_id(const wchar_t *path, unsigned long long *out);
int hb_win_entry_id(const wchar_t *path, unsigned long long *out);
int hb_win_open_read(const wchar_t *path, unsigned long long *out);
int hb_win_private(const wchar_t *path);
int hb_win_harden_directory(const wchar_t *path);
int hb_win_create_private_directory(const wchar_t *path);
int hb_win_create_stage(const wchar_t *path, unsigned long long *id);
int hb_win_is_file(const wchar_t *path, const unsigned long long *id);
int hb_win_move(const wchar_t *source, const wchar_t *target, int replace);
int hb_win_delete(const wchar_t *path);
int hb_win_flush(int fd);
intptr_t hb_win_lock(const wchar_t *lock_path, int wait_ms);
void hb_win_unlock(intptr_t lock);
int hb_win_random(unsigned char *buffer, int length);

#endif
