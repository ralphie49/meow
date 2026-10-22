def bulk_email_batches(addresses, size=50):
    """Split a mailing list into batches for a bulk send."""
    return [addresses[i:i + size] for i in range(0, len(addresses), size)]


def welcome_subject(name):
    return f"Welcome, {name}!"
