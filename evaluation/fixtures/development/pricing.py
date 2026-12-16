from decimal import Decimal


def subtotal(prices):
    return sum(prices, Decimal("0"))


def shipping(amount):
    return 0 if amount >= 50 else 6


class Cart:
    def __init__(self):
        self.prices = []

    def add(self, price):
        if price < 0:
            raise ValueError("negative price")
        self.prices.append(price)

    def total(self):
        amount = subtotal(self.prices)
        return amount + shipping(amount)
