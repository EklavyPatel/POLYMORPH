#include "stats.h"

int total(const int *readings, int count) {
    int sum = 0;
    for (int i = 0; i < count; ++i) sum += calibrate(readings[i]);
    return sum;
}
