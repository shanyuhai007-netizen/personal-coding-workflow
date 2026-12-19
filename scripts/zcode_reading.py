#!/usr/bin/env python3
"""Read-only ZCode context reading: report the context size of the latest request of the current session.

Reads ZCode's own request records under --root and writes nothing. ZCode only: the record layout is
undocumented; the paths and fields read here were checked on ZCode 3.8.1 (2026-12-02).
"""
import argparse
from functools import partial
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from typing import Callable, NamedTuple, Optional

sys.dont_write_bytecode = True

BLOCK = 1 << 20
LEVELS = 6  # Processes checked upwards from the parent, inclusive.
# sess_<uuid> for a main session, sess_subagent_agent_<uuid> for one of its child contexts.
SESSION = re.compile(r'bash-startup/(sess(?:_subagent_agent)?_[0-9a-f-]{36})/')
CHILD_SESSION_PREFIX = 'sess_subagent_agent_'
# inputTokens adds the cached input to the uncached input (2026-12-02); the basis says so.
CACHED = ' including cached input'


class Request(NamedTuple):
    """What one host record says about one request; messages is None where the record carries no such count."""
    tokens: int
    completed: Optional[str]
    messages: Optional[int]


class Source(NamedTuple):
    """The file a reading is taken from, and how the reading taken there is described."""
    path: Path
    kind: str
    select: Callable  # Gives the Request of one parsed record, or None for any other record.
    description: str  # What select looks for; named when the file holds none of it.
    basis: str
    missing: str  # The error raised when the file is not there.


def session_in_args(args):
    """Session id named in the start-up directory of a Bash process, or None."""
    found = SESSION.search(args)
    return found.group(1) if found else None


def ps_field(field, pid):
    """One column of one process as ps prints it; empty when ps cannot answer."""
    try:
        done = subprocess.run(['ps', '-o', field + '=', '-p', str(pid)], capture_output=True, text=True, check=False)
    except OSError:
        return ''
    return done.stdout.strip()


def current_session():
    """Session id from the start-up directory of the Bash process that leads to this one, or None."""
    pid = os.getppid()
    for _ in range(LEVELS):
        session = session_in_args(ps_field('args', pid))
        if session:
            return session
        pid = ps_field('ppid', pid)
        if not pid.isdigit() or int(pid) <= 1:
            return None
    return None


def nonnegative_int(value):
    return value if type(value) is int and value >= 0 else None


def text(value):
    return value if isinstance(value, str) else None


def input_tokens(part):
    """inputTokens in the usage that a response or a payload carries; None for any other shape."""
    usage = part.get('usage') if isinstance(part, dict) else None
    return nonnegative_int(usage.get('inputTokens') if isinstance(usage, dict) else None)


def model_io_request(record, query):
    """What one model_io record of one query source says about its request; None for any other record."""
    if not isinstance(record, dict) or record.get('querySource') != query:
        return None
    tokens = input_tokens(record.get('response'))
    if tokens is None:
        return None
    request = record.get('request')
    return Request(tokens, text(record.get('completedAt')),
                   nonnegative_int(request.get('messageCount') if isinstance(request, dict) else None))


main_turn = partial(model_io_request, query='main_turn')
child_turn = partial(model_io_request, query='subagent')


def child_request(record):
    """What one model_complete record says about its request; None for any other record."""
    if not isinstance(record, dict) or record.get('type') != 'model_complete':
        return None
    tokens = input_tokens(record.get('payload'))
    return None if tokens is None else Request(tokens, text(record.get('timestamp')), None)


def transcript(root, agent):
    """Newest transcript of one agent id; its directory can sit under any parent session."""
    directory = root / 'cli' / 'agents'
    found = [parent / ('agent_' + agent) / 'transcript.jsonl' for parent in directory.iterdir()] if directory.is_dir() else []
    found = [path for path in found if path.is_file()]
    return max(found, key=lambda path: path.stat().st_mtime_ns, default=None)


def parse_selected(line, select):
    """What select takes from one parsed line; None for a line that is not complete JSON."""
    try:
        record = json.loads(line)
    except ValueError:  # Half-written line: JSONDecodeError, or UnicodeDecodeError on a cut character.
        return None
    return select(record)


def last_value(path, select):
    """Value of the last complete line that select accepts, read from the end of the file."""
    with open(path, 'rb') as stream:
        end = stream.seek(0, os.SEEK_END)
        pending = b''
        while end > 0:
            start = max(0, end - BLOCK)
            stream.seek(start)
            lines = (stream.read(end - start) + pending).split(b'\n')
            pending = lines[0]  # May be cut at the block edge; the block before it completes it.
            for line in reversed(lines[1:]):
                value = parse_selected(line, select)
                if value is not None:
                    return value
            end = start
        return parse_selected(pending, select)


def source(root, session):
    """The file the reading of one session is taken from, the record looked for in it, and the basis."""
    rollout = root / 'cli' / 'rollout' / ('model-io-' + session + '.jsonl')
    if not session.startswith(CHILD_SESSION_PREFIX):
        return Source(path=rollout, kind='main', select=main_turn,
                      description='main_turn record with response.usage.inputTokens',
                      basis='ZCode model-io last main_turn response.usage.inputTokens' + CACHED + ', session ' + session,
                      missing='rollout file not found: ' + str(rollout))
    # A child's transcript is written once it has ended (ZCode 3.8.1, 2026-12-02); while it runs, its own
    # model-io file is the record being written.
    agent = session[len(CHILD_SESSION_PREFIX):]
    path = transcript(root, agent)
    if path is not None:
        return Source(path=path, kind='child', select=child_request,
                      description='model_complete record with payload.usage.inputTokens',
                      basis='ZCode child transcript last model_complete payload.usage.inputTokens' + CACHED
                      + ', agent agent_' + agent,
                      missing='transcript not found: ' + str(path))
    return Source(path=rollout, kind='child', select=child_turn,
                  description='child record with response.usage.inputTokens',
                  basis='ZCode model-io last child response.usage.inputTokens' + CACHED + ', session ' + session,
                  missing='no transcript.jsonl of agent_' + agent + ' under ' + str(root / 'cli' / 'agents')
                  + ' and rollout file not found: ' + str(rollout))


def session_reading(root, session):
    """Reading of the latest request of one session; the ValueError says why nothing could be read."""
    where = source(root, session)
    if not where.path.is_file():
        raise ValueError(where.missing)
    if not where.path.stat().st_size:
        raise ValueError('record file is empty: ' + str(where.path))
    found = last_value(where.path, where.select)
    if found is None:
        raise ValueError('no ' + where.description + ' in ' + str(where.path))
    basis = where.basis + ', completed ' + (found.completed or 'unknown')
    return {'basis': basis, 'last_request': {'tokens': found.tokens, 'basis': basis},
            'session': session, 'kind': where.kind, 'source': str(where.path),
            'completed_at': found.completed, 'message_count': found.messages}


def unavailable(reason):
    """--cost file for a stage whose reading could not be taken; nothing is estimated."""
    return {'basis': 'unavailable', 'last_request': {'basis': 'unavailable'}, 'reason': reason}


def report_problem(args, problem, code):
    """Print the failure as its exit code and output mode require, and return that exit code."""
    # With --json every failure prints the unavailable --cost file on stdout; only the text output differs.
    if args.json:
        print(json.dumps(unavailable(problem), ensure_ascii=False))
    if code == 2:  # An unidentified session also says why on stderr, with or without --json.
        print(problem, file=sys.stderr)
    elif not args.json:
        print('unavailable: ' + problem, file=sys.stderr)
        print('add --json and write the output into the stage-complete --cost file; do not estimate', file=sys.stderr)
    return code


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--session', help='Session id; taken from the Bash start-up arguments when omitted')
    parser.add_argument('--root', default=str(Path.home() / '.zcode'),
                        help='Directory holding cli/rollout and cli/agents (default: %(default)s)')
    parser.add_argument('--json', action='store_true',
                        help='Print one JSON object instead of a line of text; it serves as the stage-complete --cost file as is')
    args = parser.parse_args()
    session = args.session or current_session()
    if not session:
        return report_problem(args, 'Cannot tell which session this is; pass the id with --session', 2)
    try:
        reading = session_reading(Path(args.root).expanduser(), session)
    except (OSError, ValueError) as exc:
        return report_problem(args, str(exc), 1)
    if args.json:
        print(json.dumps(reading, ensure_ascii=False))
    else:
        print('tokens=' + str(reading['last_request']['tokens']) + ' session=' + reading['session']
              + ' kind=' + reading['kind'] + ' completed_at=' + (reading['completed_at'] or 'unknown'))
    return 0


if __name__ == '__main__':
    sys.exit(main())
