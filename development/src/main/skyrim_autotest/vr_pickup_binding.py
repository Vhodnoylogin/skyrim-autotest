"""Require the exact direct Vive pickup binding in an owned VR qualification."""

from pathlib import PureWindowsPath


DESTINATION = 'Interface/Controls/PC/controlmapvr.txt'
STOCK_SHA256 = 'a1a562ffd7537ff666cb169dd43102357fa857640d012471e2261bf6ad7b4676'
SHA256 = 'd7d948d692ecf462dd8b21bc667c8ab0d1ebf7c279f800a1eb1181a9817be72a'


def _staged_entries(configuration):
    destination = PureWindowsPath(DESTINATION)
    staged = configuration.get('staged_plugins', [])
    if not isinstance(staged, list):
        return []
    return [row for row in staged if isinstance(row, dict) and isinstance(row.get('destination'), str)
            and PureWindowsPath(row['destination']) == destination]


def is_staged(configuration):
    return any(row.get('sha256') == SHA256 for row in _staged_entries(configuration))


def require_fixture(configuration):
    """Recognize one pinned staging entry, independently of path case and slashes."""
    entries = _staged_entries(configuration)
    if (len(entries) != 1 or entries[0].get('sha256') != SHA256
            or not isinstance(entries[0].get('source'), str) or not entries[0]['source']):
        raise ValueError('Direct Vive pickup requires one exact staged controlmapvr.txt pin')
    return entries[0]


def matches(binding):
    """Check the observed direct primary mapping, not the prepared file alone."""
    if not isinstance(binding, dict):
        return False
    role = binding.get('role')
    return (role in ('left', 'right') and role == binding.get('primaryRole')
            and binding.get('event') == 'Activate' and binding.get('device') == 'vivePrimary'
            and type(binding.get('key')) is int and binding['key'] == 32)
