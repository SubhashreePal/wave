from pricing import shipping
from receipt import receipt


def test_boundary():
    assert shipping(49) == 6
    assert shipping(50) == 0


def test_receipt():
    assert receipt([10, 5]) == "Due: 21.00"
