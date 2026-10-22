import six


def is_text(value):
    return isinstance(value, six.string_types)
