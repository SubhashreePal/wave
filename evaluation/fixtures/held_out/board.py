from dispatch import urgency


def label(ticket, minutes):
    return f"{ticket}: {urgency(minutes)}"
