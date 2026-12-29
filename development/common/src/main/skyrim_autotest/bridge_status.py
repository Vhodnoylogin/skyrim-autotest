"""Capability-based MO2 session reads shared by Research and graceful shutdown."""

SESSION = 'session?include=ping'


def ping(session, fallback):
    """Older servers ignore include. Never replace a promised but broken observation."""
    caps = session.get('capabilities')
    if type(caps) is not dict:
        return None
    if 'sessionPing' not in caps or caps['sessionPing'] is False:
        return fallback()
    return session.get('ping') if caps['sessionPing'] is True else None


def idle(ping):
    return (type(ping) is dict and ping.get('ok') is True and ping.get('busyKnown') is True
            and 'busy' in ping and ping['busy'] is None)
