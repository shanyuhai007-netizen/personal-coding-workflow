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

sys.dont_write_bytecode = True

BLOCK = 1 << 20
LEVELS = 6  # Processes checked upwards from the parent, inclusive.
# sess_<uuid> for a main session, sess_subagent_agent_<uuid> for one of its subagents.
SESSION = re.compile(r'bash-startup/(sess(?:_subagent_agent)?_[0-9a-f-]{36})/')
SUBAGENT = 'sess_subagent_agent_'
# inputTokens adds the cached input to the uncached input (2026-12-02); the basis says so.
CACHED = ' including cached input'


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


def input_tokens(usage):
    tokens = usage.get('inputTokens') if isinstance(usage, dict) else None
    return tokens if type(tokens) is int and tokens >= 0 else None


def text(value):
    return value if isinstance(value, str) else None


def count(value):
    return value if type(value) is int and value >= 0 else None


def model_io_request(record, query):
    """Tokens, completion time and message count of a model_io record of one query source; None for any other record."""
    if not isinstance(record, dict) or record.get('querySource') != query:
        return None
    response = record.get('response')
    tokens = input_tokens(response.get('usage') if isinstance(response, dict) else None)
    if tokens is None:
        return None
    request = record.get('request')
    messages = request.get('messageCount') if isinstance(request, dict) else None
    return tokens, text(record.get('completedAt')), count(messages)


MAIN_TURN = partial(model_io_request, query='main_turn')
SUBAGENT_TURN = partial(model_io_request, query='subagent')


def subagent_request(record):
    """Tokens and completion time of a model_complete record; None for any other record."""
    if not isinstance(record, dict) or record.get('type') != 'model_complete':
        return None
    payload = record.get('payload')
    tokens = input_tokens(payload.get('usage') if isinstance(payload, dict) else None)
    return None if tokens is None else (tokens, text(record.get('timestamp')), None)


def transcript(root, agent):
    """Newest transcript of one agent id; its directory can sit under any parent session."""
    directory = root / 'cli' / 'agents'
    found = [parent / ('agent_' + agent) / 'transcript.jsonl' for parent in directory.iterdir()] if directory.is_dir() else []
    found = [path for path in found if path.is_file()]
    return max(found, key=lambda path: path.stat().st_mtime_ns, default=None)


def complete(line, select):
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
                value = complete(line, select)
                if value is not None:
                    return value
            end = start
        return complete(pending, select)


def read(root, session):
    """Reading of the latest request of one session; the ValueError says why nothing could be read."""
    rollout = root / 'cli' / 'rollout' / ('model-io-' + session + '.jsonl')
    if not session.startswith(SUBAGENT):
        path, kind, select, record = rollout, 'main', MAIN_TURN, 'main_turn record with response.usage.inputTokens'
        basis = 'ZCode model-io last main_turn response.usage.inputTokens' + CACHED + ', session ' + session
        missing = 'rollout file not found: ' + str(rollout)
    else:
        # A subagent's transcript is written once it has ended (ZCode 3.8.1, 2026-12-02); while it runs, its own
        # model-io file is the record being written.
        agent, kind = session[len(SUBAGENT):], 'subagent'
        path = transcript(root, agent)
        if path is not None:
            select, record = subagent_request, 'model_complete record with payload.usage.inputTokens'
            basis = ('ZCode subagent transcript last model_complete payload.usage.inputTokens' + CACHED
                     + ', agent agent_' + agent)
            missing = 'transcript not found: ' + str(path)
        else:
            path, select, record = rollout, SUBAGENT_TURN, 'subagent record with response.usage.inputTokens'
            basis = 'ZCode model-io last subagent response.usage.inputTokens' + CACHED + ', session ' + session
            missing = ('no transcript.jsonl of agent_' + agent + ' under ' + str(root / 'cli' / 'agents')
                       + ' and rollout file not found: ' + str(rollout))
    if not path.is_file():
        raise ValueError(missing)
    if not path.stat().st_size:
        raise ValueError('record file is empty: ' + str(path))
    found = last_value(path, select)
    if found is None:
        raise ValueError('no ' + record + ' in ' + str(path))
    tokens, completed, messages = found
    basis += ', completed ' + (completed or 'unknown')
    return {'basis': basis, 'last_request': {'tokens': tokens, 'basis': basis},
            'session': session, 'kind': kind, 'source': str(path), 'completed_at': completed,
            'message_count': messages}


def unavailable(reason):
    """--cost file for a stage whose reading could not be taken; nothing is estimated."""
    return {'basis': 'unavailable', 'last_request': {'basis': 'unavailable'}, 'reason': reason}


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
        reason = 'Cannot tell which session this is; pass the id with --session'
        if args.json:
            print(json.dumps(unavailable(reason), ensure_ascii=False))
        print(reason, file=sys.stderr)
        return 2
    try:
        reading = read(Path(args.root).expanduser(), session)
    except (OSError, ValueError) as exc:
        if args.json:
            print(json.dumps(unavailable(str(exc)), ensure_ascii=False))
        else:
            print('unavailable: ' + str(exc), file=sys.stderr)
            print('add --json and write the output into the stage-complete --cost file; do not estimate', file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(reading, ensure_ascii=False))
    else:
        print('tokens=' + str(reading['last_request']['tokens']) + ' session=' + reading['session']
              + ' kind=' + reading['kind'] + ' completed_at=' + (reading['completed_at'] or 'unknown'))
    return 0


if __name__ == '__main__':
    sys.exit(main())
