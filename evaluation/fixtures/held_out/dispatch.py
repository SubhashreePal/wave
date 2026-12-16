from datetime import timedelta


def deadline(opened, hours):
    return opened + timedelta(hours=hours)


def urgency(wait_minutes):
    return "urgent" if wait_minutes >= 30 else "normal"


class Queue:
    def __init__(self):
        self.pending = []

    def enqueue(self, ticket):
        if not ticket.strip():
            raise ValueError("empty ticket")
        self.pending.append(ticket)

    def take(self):
        return self.pending.pop(0) if self.pending else None
