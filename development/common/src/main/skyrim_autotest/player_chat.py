"""Polygon chat for an active player + agent session. Text never goes directly to Skyrim."""
import argparse
from pathlib import Path

from . import owner_attach, owner_text


class PlayerRoute:
    """Recheck the live session during capture. Forward on the ASR worker after a durable final."""

    def __init__(self, directory):
        self.directory = directory
        self.attached = owner_attach.describe(directory, check_http=True)
        self.bridge = None

    def check(self):
        owner_attach.recheck(self.directory, self.attached)

    def forward(self, heard):
        from .asr_bridge import ASRBridge, locked

        self.check()
        if self.bridge is None:
            agent = self.attached['agentInput']
            self.bridge = ASRBridge(self.attached['channelConfig'], heard, heard.with_name('forwarder.json'),
                                    agent['sessionId'], agent['voiceSourceId'], 0,
                                    expected_binding=agent['binding'], expected_channel=self.attached['channelIdentity'])
        with locked(self.bridge.lock):
            self.bridge.once()


def main(argv):
    if argv and argv[0] in ('submit', 'receive'):
        return owner_text.main(argv)
    parser = argparse.ArgumentParser(prog='Polygon', description=__doc__,
        epilog='Use submit or receive with owner-text options. For voice supply --device, '
               '--asr-config, --listen-lock and a fresh private --session folder.')
    parser.add_argument('command', choices=('chat', 'submit', 'receive', 'listen'))
    parser.add_argument('--run-directory', type=Path)
    options, rest = parser.parse_known_args(argv)
    if options.command == 'chat':
        if rest:
            parser.error('chat takes only --run-directory')
        try:
            return owner_text.chat(options)
        except (KeyboardInterrupt, EOFError):
            return 0
    if not options.run_directory:
        parser.error('listen requires --run-directory')
    from .voice_listener import main as listen

    return listen(rest, route=PlayerRoute(options.run_directory))
