/* All prices in cents. Invalid orders return -1. */
int valid_order(int count, int price) {
    return count >= 1 && count <= 50 && price >= 0 && price <= 500;
}

/* For 0 <= cents <= 25000, discount is in [0, cents]. */
int discount(int cents) {
    if (cents < 1000) return 0;
    return cents / 10;
}

int order_total(int count, int price) {
    if (!valid_order(count, price)) return -1;
    int cents = count * price;
    return cents - discount(cents);
}
