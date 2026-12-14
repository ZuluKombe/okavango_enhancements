"""OFL staff enter this timestamp during invoice creation, before handover."""


def time_requires_review(company, timestamp):
    return bool(timestamp) and company != "Okavango Foods Limited"
