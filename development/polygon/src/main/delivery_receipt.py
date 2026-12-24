"""Validate the operator's exact-target acknowledgment of an app delivery."""

import json


TARGET_FIELDS = ('notificationId', 'threadId', 'reportSha256')


def _unique(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError('Duplicate delivery receipt field')
        value[key] = item
    return value


def _fields(raw):
    if not isinstance(raw, str):
        raise ValueError('Structured exact-target app receipt required')
    try:
        value = json.loads(raw, object_pairs_hook=_unique)
    except ValueError as error:
        raise ValueError('Structured exact-target app receipt required') from error
    if (not isinstance(value, dict) or value.keys() != {*TARGET_FIELDS, 'messageId'}
            or any(not isinstance(item, str) or not item.strip() or not item.isprintable()
                   for item in value.values())):
        raise ValueError('Structured exact-target app receipt requires notification, thread, report hash and message ID')
    return value


def require(raw, message):
    """Return canonical JSON after binding the receipt to the verified outbox message."""
    value = _fields(raw)
    if any(value[key] != message[key] for key in TARGET_FIELDS):
        raise ValueError('Receipt must match notification, exact target and report hash')
    return json.dumps(value, sort_keys=True, ensure_ascii=False)


def repeated(stored, raw):
    """Legacy notes remain historical. New acknowledgments require an identical repeat."""
    try:
        original = _fields(stored)
    except ValueError:
        return {'duplicate': True, 'legacyReceipt': True}
    if original != _fields(raw):
        raise ValueError('Delivery already has a different retained receipt')
    return {'duplicate': True}
