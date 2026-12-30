"""Typed MCP tools exposed by a single, host-configured Autotest session."""

from copy import deepcopy
from dataclasses import dataclass

from .command_bus import BusError
from .model_guide import SECTIONS


# The stdio transport handles one call at a time. Keep status waits short
# enough that a new interactive command can still be submitted promptly.
MAX_WAIT_MS = 5000
_TEXT = {'type': 'string', 'minLength': 1}
_OBJECT = {'type': 'object'}
_WAIT = {'type': 'integer', 'minimum': 0, 'maximum': MAX_WAIT_MS, 'default': 0}
_SECTION = {'type': 'string', 'enum': list(SECTIONS), 'default': 'all'}


def wait_seconds(value):
    if type(value) is not int or not 0 <= value <= MAX_WAIT_MS:
        raise ValueError(f'waitMs must be an integer from 0 to {MAX_WAIT_MS}')
    return value / 1000


@dataclass(frozen=True)
class Tool:
    method: str
    description: str
    fields: dict
    optional: tuple = ()

    @property
    def name(self):
        return 'autotest_' + self.method

    def describe(self):
        schema = dict(type='object', properties=deepcopy(self.fields),
                      required=[k for k in self.fields if k not in self.optional],
                      additionalProperties=False)
        return dict(name=self.name, description=self.description, inputSchema=schema)

    def validate(self, arguments):
        if (type(arguments) is not dict or not arguments.keys() <= self.fields.keys()
                or any(key not in arguments and key not in self.optional for key in self.fields)):
            raise BusError('Expected exactly the declared tool arguments')
        for key, value in arguments.items():
            field = self.fields[key]
            kind = field['type']
            if kind == 'string':
                valid = type(value) is str and bool(value.strip()) and ('enum' not in field or value in field['enum'])
            elif kind == 'integer':
                valid = type(value) is int and field['minimum'] <= value <= field['maximum']
            else:
                valid = kind == 'object' and type(value) is dict
            if not valid:
                raise BusError('Invalid value for ' + key)


def registry(*, mode, fixed_scenario):
    tools = [
        Tool('guide', 'Read the full guide or just setup, platform or examples. No launch.',
             {'section': _SECTION}, ('section',)),
        Tool('example', 'Read a bundled scenario by its exact filename.', {'name': _TEXT}),
        Tool('check', 'Prepare settings and validate one scenario. No game or reservation.',
             {} if fixed_scenario else {'scenario': _OBJECT}),
        Tool('start', 'Run the checked scenario once. Only call on an authorized test instance.',
             {'checkId': _TEXT}),
        Tool('status', 'Return the current job status. Optionally wait for interactive readiness or completion.',
             {'checkId': _TEXT, 'waitMs': _WAIT}, ('waitMs',)),
    ]
    if mode == 'agent':
        tools.extend([
            Tool('action', 'Submit one live tool request. Reuse an event ID only for the identical request.',
                 {'checkId': _TEXT, 'event': _TEXT, 'action': _OBJECT}),
            Tool('finish', 'Request normal completion of the live agent hold. Poll status through restoration.',
                 {'checkId': _TEXT}),
        ])
    return {tool.name: tool for tool in tools}
