"""Read saved-profile compatibility from one trusted, running MO2 Bridge."""
from collections import Counter
import http.client
import json
import math
from pathlib import Path
import re
import time

from . import editions, storage

SCHEMA = 'skyrim-autotest/compatibility/1'
_GAMES = {'se': 'Skyrim Special Edition', 'vr': 'Skyrim VR'}
# 64 MiB of compatibility worker frames, plus the HTTP job envelope.
_MAX_REPLY = 65 * 1024 * 1024


class ResearchError(ValueError):
    """A rejected request, terminal failure or unverified report."""


def _require(condition, message):
    if not condition:
        raise ResearchError(message)


def _name(value):
    return (type(value) is str and value not in ('', '.', '..') and value == value.strip()
            and not any(c in '/\\:*?"<>|' or ord(c) < 32 for c in value))


def _job_id(value):
    return type(value) is str and re.fullmatch('[a-f0-9]{32}', value) is not None


def _number(text):
    number = float(text)
    _require(math.isfinite(number), 'Invalid numeric data in Research response')
    return number


def _validate_report(report, summary, game, profile):
    """Cross-check independent reads of the summary and full job, including gaps."""
    _require(type(report) is dict and report.get('schema') == SCHEMA and report.get('game') == game
             and report.get('source') == 'saved' and report.get('liveVerified') is False
             and type(report.get('projectionIssues')) is list and type(report.get('profiles')) is list
             and type(report.get('recommendations')) is dict
             and report.get('readComplete') is summary['readComplete'], 'Unexpected Research report')
    seen, totals = set(), []
    for row in report['profiles']:
        _require(type(row) is dict and _name(row.get('profile')) and type(row.get('counts')) is dict
                 and type(row.get('observed')) is dict and type(row.get('generators')) is dict
                 and type(row.get('findings')) is list, 'Invalid Research profile')
        name = row['profile']
        _require(name.casefold() not in seen and (profile is None or name == profile),
                 'Wrong or repeated saved profile')
        seen.add(name.casefold())
        counts = Counter()
        for item in row['findings']:
            _require(type(item) is dict and item.get('level') in ('error', 'gap', 'risk', 'review')
                     and type(item.get('rule')) is str and type(item.get('subject')) is str,
                     'Invalid compatibility finding')
            counts[item['level']] += 1
        _require(all(type(n) is int for n in row['counts'].values()) and row['counts'] == dict(counts),
                 'Inconsistent finding counts')
        _require(not (report['readComplete'] and counts['gap']), 'Complete report contains a read gap')
        totals.append(dict(profile=name, counts=row['counts']))
    _require((seen or profile is None and not report['readComplete'])
             and summary.get('profiles') == totals and type(summary.get('counts')) is dict
             and summary['counts'].get('profiles') == len(totals)
             and summary['counts'].get('projectionIssues') == len(report['projectionIssues']),
             'Research result differs from its summary')
    return report


class Client:
    """One job per client. Only an acknowledged job started here can be cancelled."""

    def __init__(self, *, port, token, profiles_path, edition, expected_instance=None,
                 expected_boot_id=None, expected_profile=None):
        _require(type(port) is int and 1 <= port <= 65535, 'Invalid Bridge port')
        _require(type(token) is str and token.isascii() and token.isprintable() and token.strip() == token
                 and token, 'Expected a Bridge token')
        _require(edition in _GAMES, 'Expected edition se or vr')
        self._profiles = Path(profiles_path)
        _require(self._profiles.is_absolute(), 'Expected an absolute MO2 profiles path')
        self._port, self._token, self._edition = port, token, edition
        self._job = None
        self._identity = self._session()
        for key, expected in [('instanceId', expected_instance), ('serverBootId', expected_boot_id),
                              ('activeProfile', expected_profile)]:
            _require(expected is None or expected == self._identity[key], 'Bridge mismatch: ' + key)

    def _request(self, route, body=None):
        # No proxy, redirects or automatic POST retries. Never echo peer payloads on transport errors.
        conn = http.client.HTTPConnection('127.0.0.1', self._port, timeout=30)
        try:
            data = None if body is None else json.dumps(body, allow_nan=False).encode()
            conn.request('GET' if body is None else 'POST', route, data,
                         {'X-Token': self._token, 'Content-Type': 'application/json'})
            reply = conn.getresponse()
            _require(reply.status == 200, f'Bridge {route.split("?")[0]} returned HTTP {reply.status}')
            raw = reply.read(_MAX_REPLY + 1)
            _require(len(raw) <= _MAX_REPLY, 'Oversized Research response')
            value = json.loads(raw.decode('utf-8'), **storage.json_checks(), parse_float=_number)
        except ResearchError:
            raise
        except (OSError, http.client.HTTPException, ValueError, RecursionError):
            raise ResearchError('Invalid or unavailable Bridge response for ' + route.split('?')[0]) from None
        finally:
            conn.close()
        _require(type(value) is dict, 'Expected a Bridge JSON object')
        return value

    def _session(self):
        session = self._request('/session')
        caps = session.get('capabilities')
        research = caps.get('research') if type(caps) is dict else None
        _require(type(research) is dict and research.get('available') is True
                 and type(research.get('modes')) is list and 'compatibility' in research['modes'],
                 'This Bridge does not offer Research compatibility')
        _require(type(session.get('profilesPath')) is str and Path(session['profilesPath']) == self._profiles
                 and all(type(session.get(key)) is str and session[key] for key in ('instanceId', 'serverBootId'))
                 and type(research.get('manifestSha256')) is str
                 and re.fullmatch('[a-f0-9]{64}', research['manifestSha256']),
                 'Wrong MO2 profiles path or missing Bridge identity')
        ping = self._request('/ping')
        _require(ping.get('ok') is True and ping.get('busyKnown') is True and 'busy' in ping
                 and ping['busy'] is None and ping.get('game') == editions.TARGETS[self._edition]['bridgeGame']
                 and _name(ping.get('profile')), 'Bridge busy, unavailable or wrong game')
        return dict(instanceId=session['instanceId'], serverBootId=session['serverBootId'],
                    activeProfile=ping['profile'], manifestSha256=research['manifestSha256'])

    def _check(self, job, *, summary=False):
        _require(self._job is not None and all(k in job and job[k] == v for k, v in self._job.items()),
                 'Research job identity or target changed')
        state = job.get('state')
        _require(state in ('running', 'cancelling', 'done', 'failed', 'timedOut', 'cancelled')
                 and job.get('terminal') is (state not in ('running', 'cancelling')),
                 'Inconsistent Research job state')
        if state == 'done':
            _require(type(job.get('complete')) is bool, 'Research completeness is missing')
            if summary:
                info = job.get('summary')
                _require(type(info) is dict and info.get('schema') == SCHEMA
                         and info.get('readComplete') is job['complete'], 'Invalid Research summary')
        else:
            _require('summary' not in job and 'result' not in job, 'Unexpected partial Research data')
        return job

    def start(self, *, profile=None, saved_id=None):
        _require(self._job is None, 'This client already owns a Research job')
        i = self._identity
        body = dict(mode='compatibility', expectedInstance=i['instanceId'],
                    expectedServerBootId=i['serverBootId'], expectedProfile=i['activeProfile'])
        if profile is not None:
            _require(_name(profile), 'Expected an exact saved profile name')
            body['profile'] = profile
        if saved_id is not None:
            _require(_job_id(saved_id), 'Invalid saved job ID')
            body['savedId'] = saved_id
        job = self._request('/research/start', body)
        _require(_job_id(job.get('id')) and type(job.get('timeoutSec')) is int and job['timeoutSec'] > 0,
                 'Missing Research job ID or timeout')
        self._job = dict(i, id=job['id'], mode='compatibility', profile=profile, timeoutSec=job['timeoutSec'])
        try:
            self._check(job)
        except ResearchError:
            self._job = None
            raise
        self._deadline = time.monotonic() + job['timeoutSec'] + 30
        return job

    def status(self):
        _require(self._job is not None, 'No acknowledged Research job')
        return self._check(self._request('/research/status?id=' + self._job['id'] + '&select=summary'), summary=True)

    def cancel(self):
        job = self.status()
        if job['terminal'] or job['state'] == 'cancelling':
            return job
        return self._check(self._request('/research/cancel', {'id': self._job['id']}))

    def wait(self):
        job = self.status()
        while not job['terminal']:
            _require(time.monotonic() < self._deadline, 'No terminal Research status for ' + job['id'])
            time.sleep(1)
            job = self.status()
        if job['state'] != 'done':
            message = str(job.get('error', '')).replace(self._token, '[redacted]')[:512]
            raise ResearchError(f"Research {job['id']} {job['state']} {message}".rstrip())
        full = self._check(self._request('/research/status?id=' + job['id']))
        _require(full['state'] == 'done' and full['complete'] is job['complete'],
                 'Research terminal result changed')
        report = _validate_report(full.get('result'), job['summary'], _GAMES[self._edition], self._job['profile'])
        _require(self._session() == self._identity, 'Bridge changed during Research')
        return report


def compatibility(*, profile=None, saved_id=None, **connection):
    """Return the original compatibility/1 document, including an explicit incomplete read."""
    client = Client(**connection)
    client.start(profile=profile, saved_id=saved_id)
    try:
        return client.wait()
    except KeyboardInterrupt:
        client.cancel()
        raise


def main(argv, config_path):
    """Optional API client, independent of run admission or game preparation."""
    import argparse
    parser = argparse.ArgumentParser(prog='skyrim-autotest --config <config.json> compatibility',
                                     description='Read saved profiles via the running Bridge Research API.')
    parser.add_argument('--profile', help='One exact saved profile name (default: all saved profiles)')
    parser.add_argument('--saved-id', help='Retained saved job from this Bridge session')
    parser.add_argument('--research-token-file', type=Path, help='Read-only token in place of the configured Bridge token')
    options = parser.parse_args(argv)
    _require(config_path is not None, 'Use --config with an external MO2 configuration')
    path = Path(config_path).resolve()
    data = json.loads(path.read_text(encoding='utf-8-sig'), **storage.json_checks())
    _require(type(data) is dict and type(data.get('schemaVersion')) is int and data['schemaVersion'] == 1
             and type(data.get('profiles')) is str and data['profiles']
             and type(data.get('game_edition')) is str and data['game_edition'] in _GAMES,
             'Expected profiles and game_edition in a version 1 configuration')
    token_path = options.research_token_file
    if token_path is None:
        _require(type(data.get('bridge_token')) is str and data['bridge_token'], 'Missing Bridge token file')
        token_path = path.parent / data['bridge_token']
    report = compatibility(port=data.get('bridge_port', 8930),
                           token=token_path.read_text(encoding='utf-8-sig').strip(),
                           profiles_path=(path.parent / data['profiles']).absolute(),
                           edition=data['game_edition'], profile=options.profile, saved_id=options.saved_id)
    print(json.dumps(report, separators=(',', ':'), allow_nan=False))
    if not report['readComplete']:
        return 2
    return int(any(p['counts'].get('error') for p in report['profiles']))
