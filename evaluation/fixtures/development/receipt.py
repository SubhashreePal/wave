from pricing import Cart


def receipt(prices):
    cart = Cart()
    for price in prices:
        cart.add(price)
    return f"Due: {cart.total():.2f}"
