"""Help guard: every ledger subcommand and business option states its use."""
import argparse
import sys
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / 'scripts'
sys.path.insert(0, str(SCRIPTS))

import evidence  # noqa: E402
import workflow  # noqa: E402


def evidence_subparsers():
    """The full CLI surface an agent reaches through evidence.py, as argparse objects."""
    parser = argparse.ArgumentParser(prog='evidence.py')
    sub = parser.add_subparsers(dest='command', required=True)
    evidence.add_evidence_parsers(sub, workflow)
    return sub


class HelpTextGuardTests(unittest.TestCase):
    def test_every_subcommand_help_states_its_use(self):
        sub = evidence_subparsers()
        helps = {action.dest: (action.help or '').strip() for action in sub._choices_actions}
        bare = sorted(name for name in sub.choices if not helps.get(name))
        self.assertEqual(bare, [])

    def test_every_business_option_help_states_its_meaning(self):
        sub = evidence_subparsers()
        bare = []
        for name, command in sub.choices.items():
            for action in command._actions:
                if action.dest == 'help' or not action.option_strings:
                    continue
                if not (action.help or '').strip():
                    bare.append(name + ' ' + ','.join(action.option_strings))
        self.assertEqual(bare, [])
