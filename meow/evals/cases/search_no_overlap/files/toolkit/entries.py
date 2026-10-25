def format_entries(entries):
    """Turn a list of entries into a bulleted text block."""
    return "\n".join(f"- {entry}" for entry in entries)


def count_entries(entries):
    return len(entries)
