/* macOS extended-ACL check for himitsu-bako (Platform.Posix on Darwin).
 *
 * Mode bits do not bound macOS extended ACLs, so an object is private only
 * if, in addition to owner-only mode bits, no ACL entry allows access.
 * Native behaviour of this file has not been verified by this project's
 * test runs (Linux only); it could not be compiled here (no macOS SDK).
 */
#include <errno.h>
#include <sys/types.h>
#include <sys/acl.h>

/* 0: no ACL entry grants access; 1: an allow entry exists;
   -1: the ACL could not be read. Follows symbolic links. */
int hb_has_allow_acl(const char *path) {
  acl_t acl = acl_get_file(path, ACL_TYPE_EXTENDED);
  if (acl == NULL) return errno == ENOENT ? 0 : -1;
  int found = 0;
  acl_entry_t entry;
  int which = ACL_FIRST_ENTRY;
  while (acl_get_entry(acl, which, &entry) == 0) {
    which = ACL_NEXT_ENTRY;
    acl_tag_t tag;
    if (acl_get_tag_type(entry, &tag) != 0) {
      found = -1;
      break;
    }
    if (tag == ACL_EXTENDED_ALLOW) {
      found = 1;
      break;
    }
  }
  acl_free(acl);
  return found;
}
