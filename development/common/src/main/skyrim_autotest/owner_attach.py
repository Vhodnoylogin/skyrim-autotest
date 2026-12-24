"""Resolve a current owned assisted session for local model and speech clients."""
import argparse
from http.client import HTTPException
import json
import os
from pathlib import Path
import sqlite3
import time

from .command_bus import BusError, action_ingress, read_interactive_route
from .command_bus_http import CommandHTTPClient
from .interactive import InteractiveError, _active_owner_hold


def _paired_hold(directory):
    state, metadata, channel, runner, game = _active_owner_hold(directory)
    config = state['configuration']
    source = action_ingress(config['interactive_session'].get('agentInput'))
    agent = metadata.get('agentInput')
    if (type(agent) is not dict or set(agent) != {*source, 'sessionId', 'actions'}
            or agent['sessionId'] != 'player-' + state['id']
            or any(agent[key] != value for key, value in source.items())
            or type(agent['actions']) is not list or not agent['actions']
            or any(type(action) is not str for action in agent['actions'])
            or len(set(agent['actions'])) != len(agent['actions'])):
        raise InteractiveError('The owned hold has no matching paired model input')
    channel_hash = metadata.get('channelConfigurationSha256')
    if not channel_hash:
        raise InteractiveError('The command channel configuration changed since interactive readiness')
    context = {'runId': state['id'], 'edition': config.get('game_edition', 'vr'),
               'channelConfig': metadata['channelConfig'], 'channelIdentity': metadata['channelIdentity'],
               'agentInput': agent,
               'http': {'host': channel['host'], 'port': channel['port'], 'verified': False}}
    owner = {'runner': runner, 'game': game, 'actionSession': metadata['sessionId'],
             'actionBinding': metadata['binding'], 'channelConfigurationSha256': channel_hash}
    return context, owner, channel, state['deadline']


def describe(directory, *, check_http=False):
    """Return just the exact live pair's local model and speech connection parameters."""
    try:
        context, owner, channel, deadline = _paired_hold(directory)
        agent = context['agentInput']
        expires, actions = read_interactive_route(channel['database'], context['channelIdentity'],
                                                  agent['sessionId'], owner['actionSession'], agent, owner['actionBinding'])
        if actions != set(agent['actions']):
            raise InteractiveError('The active route permissions differ from interactive readiness')
        if check_http:
            client = CommandHTTPClient(context['channelConfig'], timeout=3)
            if client.call('identity', {}) != context['channelIdentity']:
                raise InteractiveError('The authenticated loopback listener serves a different command channel')
        actual, owner_after, _, deadline_after = _paired_hold(directory)
        if context != actual or owner != owner_after:
            raise InteractiveError('The original assisted session changed during attachment')
        expires_after, actions_after = read_interactive_route(
            channel['database'], context['channelIdentity'], agent['sessionId'],
            owner['actionSession'], agent, owner['actionBinding'])
    except (OSError, sqlite3.Error, HTTPException) as error:
        raise InteractiveError('The original local assisted session or its channel is unavailable') from error
    cutoff = min(expires, expires_after, deadline, deadline_after)
    if actions_after != actions or cutoff <= time.time():
        raise InteractiveError('The original assisted session changed or expired during attachment')
    context['http']['verified'] = check_http
    return {'schemaVersion': 1, 'status': 'ready', **context,
            'expiresAtUnixSeconds': cutoff}


def recheck(directory, attached):
    current = describe(directory)
    if any(current[k] != attached[k] for k in ('channelIdentity', 'channelConfig', 'agentInput', 'runId')):
        raise ValueError('The original attached player route changed')
    return min(attached['expiresAtUnixSeconds'], current['expiresAtUnixSeconds'])


def main(argv=None):
    parser = argparse.ArgumentParser(prog='skyrim-autotest attach-interactive',
                                     description='Read connection details of an exact live assisted run.')
    parser.add_argument('--run-directory', type=Path, required=True)
    parser.add_argument('--check-http', action='store_true', help='Check the authenticated local HTTP listener')
    options = parser.parse_args(argv)
    if os.name != 'nt':
        raise InteractiveError('Interactive owner commands require Windows')
    try:
        result = describe(options.run_directory, check_http=options.check_http)
    except BusError as error:
        raise InteractiveError(str(error)) from error
    print(json.dumps(result, indent=2))
    return 0
