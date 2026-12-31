#include "stats.h"
#include <stdio.h>

void report(int sum) {
    printf("Sum in tenths = %d\n", sum);
}

int main(void) {
    int values[64];
    int count = parse_csv("3,5,7", values);
    if (count < 0) return 1;
    report(total(values, count));
    return 0;
}
