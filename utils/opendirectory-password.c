/*
 * opendirectory-password — set or verify a local user's password via the
 * OpenDirectory framework, reading the password from stdin so it never
 * appears in argv or audit logs.
 *
 * Usage:
 *   opendirectory-password set-user <username>    # exit 0/1/2
 *   opendirectory-password verify-user <username> # exit 0 on match, 1 on mismatch
 *
 * For `set-user`, the password is set unconditionally (no old password
 * required), which requires running as root, mirroring `dscl -passwd`.
 */
#include <CoreFoundation/CoreFoundation.h>
#include <CFOpenDirectory/CFOpenDirectory.h>

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

static void fail(CFStringRef msg)
{
    if (msg) {
        fprintf(stderr, "opendirectory-password: %s\n",
                CFStringGetCStringPtr(msg, kCFStringEncodingUTF8)
                    ? CFStringGetCStringPtr(msg, kCFStringEncodingUTF8)
                    : "unknown CFString error");
    }
    exit(2);
}

static CFStringRef copy_pw_from_stdin(void)
{
    uint8_t buf[4096];
    char *data = NULL;
    size_t len = 0, cap = 0;

    for (;;) {
        ssize_t n = read(STDIN_FILENO, buf, sizeof(buf));
        if (n < 0) {
            free(data);
            fail(CFSTR("failed to read password from stdin"));
        }
        if (n == 0) {
            break;
        }
        if (len + (size_t)n > cap) {
            cap += 4096;
            char *next = realloc(data, cap);
            if (!next) {
                free(data);
                fail(CFSTR("out of memory"));
            }
            data = next;
        }
        memcpy(data + len, buf, (size_t)n);
        len += (size_t)n;
    }

    if (len == 0) {
        free(data);
        fail(CFSTR("no password read from stdin"));
    }

    CFStringRef pw = CFStringCreateWithBytes(kCFAllocatorDefault, (const UInt8 *)data,
                                             (CFIndex)len, kCFStringEncodingUTF8, false);
    free(data);
    if (!pw) {
        fail(CFSTR("password is not valid UTF-8"));
    }
    return pw;
}

static CFStringRef error_description(CFErrorRef err)
{
    if (!err) {
        return NULL;
    }
    return CFErrorCopyDescription(err);
}

static char *cstring_copy(CFStringRef s)
{
    if (!s) {
        char *null_str = strdup("(null)");
        return null_str;
    }
    CFIndex len = CFStringGetMaximumSizeForEncoding(CFStringGetLength(s),
                                                    kCFStringEncodingUTF8);
    char *out = malloc((size_t)len + 1);
    if (!out) {
        return strdup("(out of memory)");
    }
    if (!CFStringGetCString(s, out, len + 1, kCFStringEncodingUTF8)) {
        free(out);
        return strdup("(unprintable)");
    }
    return out;
}

static void print_error(CFErrorRef err, const char *msg)
{
    char *desc = cstring_copy(error_description(err));
    fprintf(stderr, "opendirectory-password: %s: %s\n", msg ? msg : "error", desc);
    free(desc);
}

int main(int argc, char **argv)
{
    if (argc != 3 || (strcmp(argv[1], "set-user") != 0 && strcmp(argv[1], "verify-user") != 0)) {
        fprintf(stderr,
                "usage: %s set-user|verify-user <username>\n"
                "reads the password from stdin\n",
                argv[0]);
        return 2;
    }

    CFStringRef name = CFStringCreateWithCString(kCFAllocatorDefault, argv[2],
                                                 kCFStringEncodingUTF8);
    if (!name) {
        fail(CFSTR("username is not valid UTF-8"));
    }
    CFStringRef pw = copy_pw_from_stdin();

    CFErrorRef err = NULL;

    ODNodeRef node = ODNodeCreateWithNodeType(kCFAllocatorDefault, kODSessionDefault,
                                              kODNodeTypeLocalNodes, &err);
    if (!node) {
        print_error(err, "cannot open local node");
        if (err) CFRelease(err);
        CFRelease(pw);
        CFRelease(name);
        return 2;
    }

    ODRecordRef record = ODNodeCopyRecord(node, kODRecordTypeUsers, name, NULL, &err);
    if (!record) {
        fprintf(stderr, "opendirectory-password: no such user '%s'", argv[2]);
        if (err) {
            char *desc = cstring_copy(error_description(err));
            fprintf(stderr, ": %s", desc);
            free(desc);
        }
        fprintf(stderr, "\n");
        if (err) CFRelease(err);
        CFRelease(node);
        CFRelease(pw);
        CFRelease(name);
        return 2;
    }

    int rc;
    if (strcmp(argv[1], "set-user") == 0) {
        if (ODRecordChangePassword(record, NULL, pw, &err)) {
            rc = 0;
        } else {
            print_error(err, "set password failed");
            rc = 1;
        }
    } else {
        rc = ODRecordVerifyPassword(record, pw, &err) ? 0 : 1;
        if (rc != 0) {
            print_error(err, "verification failed");
        }
    }

    if (err) CFRelease(err);
    CFRelease(record);
    CFRelease(node);
    CFRelease(pw);
    CFRelease(name);

    return rc;
}