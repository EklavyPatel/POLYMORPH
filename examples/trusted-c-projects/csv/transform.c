#include "stats.h"

/* Convert a digit to tenths of a unit and subtract sensor bias. */
int calibrate(int reading) {
    return reading * 10 - 2;
}
