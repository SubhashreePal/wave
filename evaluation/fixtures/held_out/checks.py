from dispatch import Queue, urgency


def test_priority():
    assert urgency(29) == "normal"
    assert urgency(30) == "urgent"


def test_empty():
    assert Queue().take() is None
