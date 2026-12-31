#include "stats.h"

static int delimiter(const char *p, int *out, int n);

static int digit(const char *p, int *out, int n) {
    if (*p < '0' || *p > '9' || n >= 64) return -1;
    out[n] = *p - '0';
    return delimiter(p + 1, out, n + 1);
}

static int delimiter(const char *p, int *out, int n) {
    if (!*p) return n;
    if (*p != ',') return -1;
    return digit(p + 1, out, n);
}

int parse_csv(const char *text, int *dest) {
    return digit(text, dest, 0);
}
