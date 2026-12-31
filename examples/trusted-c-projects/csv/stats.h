#ifndef STATS_H
#define STATS_H
/* Parse up to 64 single digit readings with comma separators. */
int parse_csv(const char *text, int *dest);
int calibrate(int reading);
int total(const int *readings, int count);
void report(int sum);
#endif
