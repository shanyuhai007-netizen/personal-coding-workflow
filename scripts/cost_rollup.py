#!/usr/bin/env python3
"""Read-only ZCode cost rollup: sum the recorded usage of every request of the selected sessions.

Reads ZCode's own request records under --root and writes nothing. ZCode only: the record layout is
undocumented; the paths and fields read here were checked on ZCode 3.8.1 (2026-12-02, 2026-12-17).
The JSON printed is the cost contract of docs/COST.md.
"""
import argparse
from collections import Counter
import datetime
import fnmatch
import json
from pathlib import Path, PurePath
import re
import sys
import time

sys.dont_write_bytecode = True  # Before the import: the cache file would be written while importing.
import zcode_reading as reading

SCHEMA = 'personal-coding/cost-rollup/1'
STAGE_SCHEMA = 'personal-coding/cost-stage/1'
UNKNOWN = 'unknown'
CHILD_QUERY = 'subagent'
# Field of the rollup: field of the host's usage object.
FIELDS = (('input_tokens', 'inputTokens'), ('output_tokens', 'outputTokens'), ('total_tokens', 'totalTokens'),
          ('cache_read_tokens', 'cacheReadTokens'), ('cache_write_tokens', 'cacheWriteTokens'))
# The session id shapes of zcode_reading.SESSION: sess_<uuid>, or sess_subagent_agent_<uuid> for a child.
SESSION_ID = re.compile(r'sess(?:_subagent_agent)?_[0-9a-f-]{36}')
ROLLOUT = 'model-io-'
# The name of the host's daily logs, cli/log/zcode-<date>.jsonl (ZCode 3.8.1, 2026-12-17): what is read and what is
# counted as a log are the same files, and is_log is the one judgment of the name for both.
LOG_NAME = 'zcode-*.jsonl'
# The log event of a request that is not streamed into a model-io file (devbox, 2026-12-17: project_memory_extract
# and session_title, each with sessionId, requestId and the five usage counts).
GENERATED = 'model.sdk.generate.completed'
ABORTED = ('abort', 'aborted', 'cancel', 'cancelled', 'canceled')
BASIS = ('Sum of the recorded usage of every request under the selected roots, one request per (host, session, '
         'request id) and one per record that carries no request id, so a request recorded with an id in one file and '
         'without one in another is counted twice; a group lists in unknown_fields every field that at least one of its '
         'requests lacks, and each of its sums is then a known lower bound, never an estimate. Nothing is read from a '
         'context reading.')
AUXILIARY_BASIS = ('The requests that only the daily logs under cli/log record, each read from its generateText '
                   'completion and merged by request key: a request that a model-io file or a transcript also holds is '
                   'a duplicate and is not counted here. They are in the totals. The logs are kept for days, not for '
                   'the life of the host, so an older request of this kind is invisible, not zero. A completion that '
                   'names no session is counted where it is read and never archived: unattributed_records is what the '
                   'live logs hold, and null where no live root was read. A completion that names a session that is not '
                   'shaped like a session id is counted the same way. A record file whose incomplete usage gave way to '
                   'the complete record of a log does not make the request the log\'s alone.')
INPUT_BASIS = ('input_tokens is the host inputTokens, which already includes cached input: cache_read_tokens and '
               'cache_write_tokens are reported as parts of it and are never added to it. output_tokens is counted '
               'on its own. total_tokens is the host totalTokens as recorded, not recomputed.')
STAGE_BASIS = ('Sum of the recorded usage of every request whose completion falls in the stage window of the session '
               'it belongs to, one request per (host, session, request id): main_total is the named session\'s own '
               'requests, child_total those of its children in a window of their own, and total counts each of them '
               'once. A request outside every window is unmapped, counted in coverage.stage_unmapped and named in '
               'unknown; nothing is estimated or filled with 0. last_request, when the file carries it, is a context '
               'snapshot and is neither added to nor taken from these sums.')


class Problem(Exception):
    """A run that cannot roll anything up; code is its exit status."""

    def __init__(self, reason, code):
        super().__init__(reason)
        self.code = code


def moment(value):
    """POSIX time of an ISO-8601 moment, taken as UTC where it has no zone; None for anything else."""
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.datetime.fromisoformat(value[:-1] + '+00:00' if value.endswith('Z') else value)
    except ValueError:
        return None
    return (parsed if parsed.tzinfo else parsed.replace(tzinfo=datetime.timezone.utc)).timestamp()


def usage_of(box):
    """The five counts in the usage that a response or a payload carries; None wherever a count is missing."""
    usage = box.get('usage') if isinstance(box, dict) else None
    usage = usage if isinstance(usage, dict) else {}
    return {name: reading.nonnegative_int(usage.get(key)) for name, key in FIELDS}


def model_name(model):
    """provider/model of the model a request went to; unknown where the record does not say."""
    if isinstance(model, str):
        return model
    parts = [reading.text(model.get(key)) for key in ('providerId', 'modelId')] if isinstance(model, dict) else []
    return '/'.join(part for part in parts if part) or UNKNOWN


def request_of(session, request, when, model, query, attempt, finish, failed, usage):
    return {'session': session, 'request': request, 'when': when, 'model': model, 'query': query, 'attempt': attempt,
            'finish': finish, 'failed': failed, 'usage': usage}


def session_of(record, session):
    """The session a record belongs to: the sessionId it carries where that is a session id, else the session of the
    file it was read from, which is None for a line of a daily log. A sessionId of any other shape is a damaged field:
    it files the request under neither itself nor a name that is no session."""
    own = reading.text(record.get('sessionId'))
    return own if isinstance(own, str) and SESSION_ID.fullmatch(own) else session


def failed_of(finish, record, box):
    """Whether a record says that its request failed: by a finish reason "error", or by an error that is not empty
    in the record or in the response or payload it carries. "error": null has not failed."""
    return finish == 'error' or bool(record.get('error')) or bool(box.get('error'))


def rollout_request(record, session):
    """What one model-io record says about its request; None for a record of any other type."""
    if record.get('type') != 'model_io':
        return None
    response = record.get('response')
    response = response if isinstance(response, dict) else {}
    finish = reading.text(response.get('finishReason'))
    return request_of(session=session_of(record, session),
                      request=reading.text(record.get('requestId')), when=moment(record.get('completedAt')),
                      model=model_name(record.get('model')), query=reading.text(record.get('querySource')) or UNKNOWN,
                      attempt=reading.nonnegative_int(record.get('attempt')), finish=finish,
                      failed=failed_of(finish, record, response), usage=usage_of(response))


def transcript_request(record, session):
    """What one model_complete entry of a child's transcript says about its request; None for any other entry.
    ZCode writes no requestId, attempt or model into it (independent review, 2026-12-17, 767 entries: one traceId
    for a whole session, sequenceNumber 0 on every entry), so an entry that carries no requestId stands for a
    request of its own."""
    if record.get('type') != 'model_complete':
        return None
    payload = record.get('payload')
    payload = payload if isinstance(payload, dict) else {}
    finish = reading.text(payload.get('finishReason')) or reading.text(payload.get('stopReason'))
    return request_of(session=session_of(record, session),
                      request=reading.text(record.get('requestId')) or reading.text(payload.get('requestId')),
                      when=moment(record.get('timestamp')), model=model_name(payload.get('model') or record.get('model')),
                      query=CHILD_QUERY, attempt=reading.nonnegative_int(payload.get('attempt')), finish=finish,
                      failed=failed_of(finish, record, payload), usage=usage_of(payload))


def log_request(record, session):
    """What one generateText completion of the daily log says about its request; None for any other log line. The
    requests the host makes on its own account are recorded here and, as a rule, in no model-io file (devbox,
    2026-12-17). A completion that names no session, or none shaped like a session id, is returned with none and is
    only counted. The response body of the event is never read."""
    if record.get('event') != GENERATED:
        return None
    context = record.get('context')
    context = context if isinstance(context, dict) else {}
    finish = reading.text(context.get('finishReason'))
    return request_of(session=session_of(record, None), request=reading.text(context.get('requestId')),
                      when=moment(record.get('timestamp')),
                      model=model_name({'providerId': context.get('providerId'), 'modelId': context.get('modelId')}),
                      query=reading.text(context.get('querySource')) or UNKNOWN,
                      attempt=reading.nonnegative_int(context.get('attempt')), finish=finish,
                      failed=failed_of(finish, context, context), usage=usage_of(context))


def is_log(path):
    """Whether a record file is one of the host's daily logs, by the name of the file alone: a directory on the way
    to it that is named like a log, a root called zcode-something for one, does not make a record file a log."""
    return fnmatch.fnmatchcase(PurePath(path).name, LOG_NAME)


def logs(root):
    """The daily logs under one root that hold anything, oldest first."""
    folder = root / 'cli' / 'log'
    return [path for path in sorted(folder.iterdir()) if is_log(path) and path.is_file() and path.stat().st_size] \
        if folder.is_dir() else []


def from_log(request):
    """Whether the record of a request was read from a daily log: an auxiliary request of the host's own, unless a
    record file holds the request too."""
    return is_log((request.get('place') or ('',))[0])


def logs_of(root, host, selected, everything, notes):
    """What the daily logs add for the selected sessions: the requests that no model-io file or transcript records.
    The other events of a log are not record types and are not counted."""
    found, paths = [], []
    for path in logs(root):
        hits, bad, _ = read(path, log_request, None, host)
        notes['bad_lines'] += bad
        paths.append(str(path))
        for hit in hits:
            if hit['session'] is None:
                notes['unattributed'] += 1
            elif everything or hit['session'] in selected:
                found.append(hit)
    return found, paths


def read(path, take, session, host):
    """Requests that one record file holds, the lines that are not records and the other record types."""
    hits, bad, others = [], 0, Counter()
    with open(path, 'rb') as stream:
        for order, line in enumerate(stream):
            if not line.strip():
                continue
            try:
                record = json.loads(line)
            except ValueError:  # Half-written or damaged line: JSONDecodeError, or UnicodeDecodeError.
                bad += 1
                continue
            if not isinstance(record, dict):
                bad += 1
                continue
            found = take(record, session)
            if found is None:
                others[reading.text(record.get('type')) or UNKNOWN] += 1
                continue
            hits.append(dict(found, host=host, place=(str(path), order)))
    return hits, bad, others


def entry_of(session, entry, path):
    """One session's mapping entry as this tool uses it; the Problem names the session, the file and what is wrong
    with it. parent, ledger and stages may be absent or null: any other shape of them cannot be used."""
    where = 'mapping entry of session %s in %s' % (session, path)
    if not isinstance(entry, dict):
        raise Problem(where + ' is not an object', 2)
    parent, ledger, stages = (entry.get(name) for name in ('parent', 'ledger', 'stages'))
    if parent is not None and not isinstance(parent, str):
        raise Problem(where + ' has a "parent" that is not a string', 2)
    if ledger is not None and not isinstance(ledger, str):
        raise Problem(where + ' has a "ledger" that is not a path', 2)
    if stages is not None and (not isinstance(stages, list) or any(not isinstance(stage, dict) for stage in stages)):
        raise Problem(where + ' has "stages" that are not a list of objects', 2)
    return {'parent': parent, 'ledger': ledger, 'stages': stages or []}


def links_of(paths):
    """Session entries of the mapping files, merged; the Problem names what cannot be used."""
    links = {}
    for path in paths:
        try:
            document = json.loads(Path(path).read_text(encoding='utf-8'))
        except (OSError, ValueError) as exc:
            raise Problem('mapping file cannot be read: %s' % path, 2) from exc
        sessions = document.get('sessions') if isinstance(document, dict) else None
        if not isinstance(sessions, dict):
            raise Problem('mapping file has no "sessions" object: %s' % path, 2)
        for session, entry in sessions.items():
            links[session] = entry_of(session, entry, path)
    return links


def mapped_parent(session, links):
    """The parent that the mapping gives to a child session; None for a main session, whatever its entry says."""
    entry = links.get(session)
    return (entry['parent'] or None) if entry and session.startswith(reading.CHILD_SESSION_PREFIX) else None


def windows(entry, session, allow_empty=False):
    """Stage windows of one session's mapping entry as (from, until, stage), start included and end excluded;
    the explicit windows come first, then one window per stage completion of the ledger. A completed stage ends
    where its first stage cost recorded its window, which is when that stage's work ended; without one it ends at
    its completion time, which is late whenever stage-complete ran late. The first ledger window opens at the
    beginning of time and stages that completed at one moment keep the order of the ledger. A ledger without any
    completion is refused unless allow_empty, the reading of a first stage."""
    found = []
    for stage in entry['stages']:
        start, end = moment(stage.get('from')), moment(stage.get('until'))
        if start is None or end is None or start > end or not reading.text(stage.get('stage')):
            raise Problem('stage window of session %s needs from, until and stage' % session, 2)
        found.append((start, end, stage['stage']))
    if entry.get('ledger'):
        completed = ledger_windows(entry['ledger'])
        if not completed and not allow_empty:
            raise Problem('ledger %s has no stage completion' % entry['ledger'], 2)
        found.extend(completed)
    return found


def with_pending(found, pending, until):
    """found with the stage being completed as one more window, from its latest boundary to the moment its reading
    is taken, unless one of them already carries its name."""
    if pending is not None and all(name != pending for _, _, name in found):
        found = found + [(max((end for _, end, _ in found), default=float('-inf')), until, pending)]
    return found


def ledger_windows(ledger):
    """One window per stage completion of a task record, earliest completion first."""
    try:
        task = json.loads(Path(ledger).read_text(encoding='utf-8'))
        firsts = [(stage.get('id'), stage['costs'][0]) for stage in task['stages']
                  if isinstance(stage, dict) and stage.get('costs') and isinstance(stage['costs'][0], dict)]
    except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError) as exc:
        raise Problem('stage completions of ledger %s cannot be read: %s' % (ledger, exc), 2) from exc
    completions = []
    for name, first in firsts:
        recorded = first.get('cumulative')
        if recorded is None or recorded == {'basis': 'unavailable'}:
            at = first.get('at')  # No stage cost was recorded, or none could be read: the completion time stands.
        else:
            window = recorded.get('window') if isinstance(recorded, dict) else None
            at = moment(window.get('until')) if isinstance(window, dict) else None
            if at is None:
                # A stage cost that claims a boundary and has none that can be read is refused, not passed over: the
                # completion time it would fall back to is late whenever stage-complete ran late.
                raise Problem('stage %s of ledger %s records a stage cost without a readable window until: %r'
                              % (name, ledger, window), 2)
        if type(at) not in (int, float):
            raise Problem('stage %s of ledger %s has no numeric completion time: %r' % (name, ledger, at), 2)
        completions.append((float(at), reading.text(name) or UNKNOWN))
    found, start = [], float('-inf')
    for end, name in sorted(completions, key=lambda completion: completion[0]):
        found.append((start, end, name))
        start = end
    return found


def stage_of(when, session_windows):
    for start, end, name in session_windows:
        if when is not None and start <= when < end:
            return name
    return UNKNOWN


def sources(root, named, everything, links):
    """Sessions under one root that the run takes, each with its record files and its parent: those named and their
    children, or every one. A parent is read from the directory a child sits in under agents/, or else from the
    mapping; the mapping's parent is for child sessions only."""
    rollout, agents = root / 'cli' / 'rollout', root / 'cli' / 'agents'
    files, transcripts, children = {}, {}, {}
    for path in sorted(rollout.glob(ROLLOUT + '*.jsonl')):
        session = path.name[len(ROLLOUT):-len('.jsonl')]
        if SESSION_ID.fullmatch(session):
            files.setdefault(session, []).append((path, rollout_request, session))
    for path in sorted(agents.glob('*/agent_*')):
        parent, child = path.parent.name, reading.CHILD_SESSION_PREFIX + path.name[len('agent_'):]
        if not path.is_dir() or not (SESSION_ID.fullmatch(parent) and SESSION_ID.fullmatch(child)):
            continue
        children.setdefault(child, parent)  # A child sits in a directory under its parent.
        transcript = path / 'transcript.jsonl'
        if transcript.is_file():
            transcripts.setdefault(child, []).append((transcript, transcript_request, child))
    chosen = {}
    for session in named:
        chosen.setdefault(session, None)
        for child, parent in children.items():
            if parent == session:
                chosen.setdefault(child, session)
        for child in links:
            if child.startswith(reading.CHILD_SESSION_PREFIX) and links[child]['parent'] == session:
                chosen.setdefault(child, session)
    if everything:
        for session in [*files, *transcripts, *children]:  # A child directory without records is taken too.
            chosen.setdefault(session, None)
    found = []
    for session, parent in chosen.items():
        parent = parent or children.get(session) or mapped_parent(session, links)
        found.append({'session': session, 'parent': parent, 'named': session in named,
                      'paths': [*files.get(session, []), *transcripts.get(session, [])]})
    return sorted(found, key=lambda item: item['session'])


def missing_reason(root, chosen):
    """Why a named session brought no request: no record file, only empty ones, or none with a usable record."""
    empty = [path for path, _, _ in chosen['paths'] if not path.stat().st_size]
    if len(empty) == len(chosen['paths']):
        if not empty:
            rollout = root / 'cli' / 'rollout' / (ROLLOUT + chosen['session'] + '.jsonl')
            hint = (' and no transcript.jsonl of agent_%s under %s' % (chosen['session'][len(reading.CHILD_SESSION_PREFIX):], root / 'cli' / 'agents')
                    if chosen['session'].startswith(reading.CHILD_SESSION_PREFIX) else '')
            return 'rollout file not found: ' + str(rollout) + hint
        return 'record file is empty: ' + ', '.join(str(path) for path in empty)
    return 'no request records for session %s (record files: %s)' % (chosen['session'], ', '.join(str(path) for path, _, _ in chosen['paths']))


def unique(hits, notes):
    """One request per (host, session, request id); a hit without an id stands alone, is a request of its own and
    is counted in records_without_request_id. Where a request was recorded more than once the first complete record
    is kept and every other one is counted; the record named in dropped is the one whose usage was passed over, so a
    record that gave way to a complete one read later is not lost to the reader."""
    kept, order = {}, []
    for hit in hits:
        key = (hit['host'], hit['session'], hit['request'] or hit['place'])
        if key not in kept:
            kept[key] = hit
            order.append(key)
            notes['records_without_request_id'] += hit['request'] is None
            continue
        previous = kept[key]
        conflicting = hit['usage'] != previous['usage']
        notes['duplicate_records_dropped'] += 1
        notes['conflicting_duplicates'] += conflicting
        if None in previous['usage'].values() and None not in hit['usage'].values():
            kept[key] = hit
            hit = previous
        # Which record was dropped, for a reader that counts a record two runs both saw only once.
        notes.setdefault('dropped', []).append((key, hit['place'], conflicting))
    return [kept[key] for key in order]


def auxiliary_of(requests, notes):
    """What the daily logs added, so that their part of the totals can be told from the model-io part: never an
    estimate, and a ratio of None where there is no request to take one over."""
    dropped = notes.get('dropped', [])
    # A logged completion is also recorded only where a record file holds its request: its own archived copy, which
    # a rollup over the archive and the live root drops it for, is not another record. A record file whose usage gave
    # way to the complete record of the log holds it as well: the request summed is then the log's record, and it is
    # still not the log's alone.
    filed = {(request['host'], request['session'], request['request']) for request in requests
             if request['request'] and not from_log(request)}
    filed.update(key for key, place, _ in dropped if isinstance(key[2], str) and not from_log({'place': place}))

    def key(request):
        return request['host'], request['session'], request['request']

    own = [request for request in requests if from_log(request) and key(request) not in filed]
    complete = sum(all(value is not None for value in request['usage'].values()) for request in own)
    # The requests whose log completion a record file holds too: dropped for that record, or summed by it.
    logged = {request_key for request_key, place, _ in dropped if from_log({'place': place})} \
        | {key(request) for request in requests if from_log(request)}
    return {'basis': AUXILIARY_BASIS, 'requests_count': len(own),
            'by_source': dict(sorted(Counter(request['query'] for request in own).items())),
            'usage_complete': complete, 'usage_complete_ratio': complete / len(own) if own else None,
            'records_also_recorded': len(logged & filed),
            'unattributed_records': notes.get('unattributed', 0)}


def bucket(requests):
    """Counts of one group of requests; each sum runs over the requests that carry the field."""
    data = {'requests_count': len(requests), 'unmapped_requests': sum(request['stage'] == UNKNOWN for request in requests)}
    for name, _ in FIELDS:
        data[name] = sum(request['usage'][name] or 0 for request in requests)
    data['unknown_fields'] = sorted(name for name, _ in FIELDS if any(request['usage'][name] is None for request in requests))
    return data


def groups(requests, field, key):
    """One bucket per value of a request field, in value order."""
    found = {}
    for request in requests:
        found.setdefault(request[field], []).append(request)
    return [dict(bucket(own), scope={key: value}) for value, own in sorted(found.items())]


def stage_bucket(requests):
    """Counts of the requests attributed to a stage: the rollup's sums over them and what their records show of
    failure, abort, retry and missing usage."""
    return {**{name: value for name, value in bucket(requests).items() if name != 'unmapped_requests'},
            'failed_requests': sum(request['failed'] for request in requests),
            'aborted_requests': sum(request['finish'] in ABORTED for request in requests),
            'retried_requests': sum(request['attempt'] is not None and request['attempt'] > 1 for request in requests),
            'requests_without_usage': sum(all(value is None for value in request['usage'].values()) for request in requests)}


def stamp(when):
    return datetime.datetime.fromtimestamp(when, datetime.timezone.utc).isoformat().replace('+00:00', 'Z')


def stage_cost(requests, notes, session, stage, session_windows, explicit):
    """The --cost file of stage-complete for one stage, or None where the session has no window for it. The stage
    being completed ends when this reading is taken; that moment is its boundary in the ledger, so a completion
    recorded later does not move it. The window of the named session is not inherited by its children: a child's
    requests are attributed only through a window of its own in the mapping."""
    window = next(((start, end) for start, end, name in session_windows if name == stage), None)
    if window is None:
        return None
    start, end = window
    own = [request for request in requests if request['stage'] == stage]
    total, total_requests = stage_bucket(own), len(requests)
    complete = sum(all(value is not None for value in request['usage'].values()) for request in requests)
    children = sorted({child for _, child in notes['children_without_records']})
    # A request of another stage is neither mapped here nor unmapped: the rollup's unmapped count is what makes
    # the stage a lower bound.
    unmapped = sum(request['stage'] == UNKNOWN for request in requests)
    unknown = ['compactions'] + ['usage'] * bool(total['unknown_fields']) + ['unmapped_requests'] * bool(unmapped) \
        + ['children_without_records'] * bool(children)
    cumulative = {
        'schema': STAGE_SCHEMA, 'basis': STAGE_BASIS, 'stage': stage, 'session': session,
        'window': {'from': None if start == float('-inf') else stamp(start), 'until': stamp(end),
                   'basis': 'explicit' if explicit else 'ledger'},
        'main_total': stage_bucket([request for request in own if not request['session'].startswith(reading.CHILD_SESSION_PREFIX)]),
        'child_total': stage_bucket([request for request in own if request['session'].startswith(reading.CHILD_SESSION_PREFIX)]),
        'total': total,
        'coverage': {'requests_total': total_requests, 'usage_complete': complete,
                     'usage_complete_ratio': complete / total_requests if total_requests else None,
                     'stage_mapped': len(own), 'stage_unmapped': unmapped,
                     'stage_coverage_ratio': len(own) / total_requests if total_requests else None,
                     'children_without_records': children},
        'lower_bound': bool(total['unknown_fields']) or bool(unmapped) or bool(children),
        'unknown': sorted(unknown),
        'compactions': None,
    }
    print(json.dumps({'basis': 'scripts/cost_rollup.py --stage-cost over the host records of session ' + session
                      + '; cumulative is the stage cost of docs/COST.md', 'cumulative': cumulative},
                     sort_keys=True, ensure_ascii=False))
    return 0


def conflict_order(key):
    """The order of the conflicting requests: by host, by session, then by request id or by the place of the record
    that carries none. An id is a string and a place a tuple, which Python does not compare, so each kind is ranked
    in a group of its own: the records without an id, then the requests with one."""
    host, session, third = key
    if isinstance(third, str):
        return host, session or '', 1, third
    return host, session or '', 0, third or ('', 0)


def observe(requests, notes):
    """What the records show of failures, retries, aborts and damaged input, and what they cannot show."""

    def carries(request, names):
        return all(request['usage'][name] is not None for name in names)

    cache = ('cache_read_tokens', 'cache_write_tokens')
    whole = ('input_tokens', 'output_tokens', 'total_tokens')
    return {
        'basis': 'Counted on the records that carry them: a failure is a finishReason "error" (the stopReason of a '
                 'transcript entry) or an error that is not empty in the record or in its response or payload, '
                 'an abort is a finishReason in %s, a retry is attempt above 1; attempts that left no record are not '
                 'visible, and neither is a retry in a transcript, which records no attempt. Compaction and idle time '
                 'leave nothing in a record, so both are unknown (null), not zero.' % (ABORTED,),
        'finish_reasons': dict(sorted(Counter(request['finish'] or UNKNOWN for request in requests).items())),
        'failed_requests': sum(request['failed'] for request in requests),
        'aborted_requests': sum(request['finish'] in ABORTED for request in requests),
        'retried_requests': sum(request['attempt'] is not None and request['attempt'] > 1 for request in requests),
        'requests_without_usage': sum(all(value is None for value in request['usage'].values()) for request in requests),
        'requests_without_time': sum(request['when'] is None for request in requests),
        'records_without_request_id': notes['records_without_request_id'],
        'duplicate_records_dropped': notes['duplicate_records_dropped'],
        'conflicting_duplicates': notes['conflicting_duplicates'],
        'bad_lines': notes['bad_lines'],
        'other_record_types': dict(sorted(notes['other'].items())),
        'empty_files': sorted(notes['empty']),
        'cache_exceeds_input_requests': sum(carries(request, ('input_tokens', *cache))
                                             and request['usage'][cache[0]] + request['usage'][cache[1]] > request['usage']['input_tokens']
                                             for request in requests),
        'total_mismatch_requests': sum(carries(request, whole)
                                        and request['usage']['total_tokens'] != request['usage']['input_tokens']
                                        + request['usage']['output_tokens'] for request in requests),
        'compactions': None,
        'idle': None,
        'auxiliary': auxiliary_of(requests, notes),
        # The requests whose records disagree on usage; the first complete record is the one summed. Each is named
        # by its key: host, session and request id, or host, session and the place of the record where it has none.
        'conflicting_requests': sorted({tuple(key) for key, _, conflicting in notes.get('dropped', []) if conflicting},
                                       key=conflict_order)}


def rollup(requests, parent_of, paths, notes):
    """The JSON object: the totals of everything selected, then the same counts per scope."""
    grouped = {}
    for request in requests:
        grouped.setdefault((request['host'], request['session']), []).append(request)

    def entry(key):
        host, session = key
        kind = 'child' if session.startswith(reading.CHILD_SESSION_PREFIX) else 'main'
        kids = [other for other in sorted(grouped) if kind == 'main' and other[0] == host and parent_of.get(other) == session]
        return dict(bucket(grouped[key]), scope={'host': host, 'session': session, 'kind': kind, 'parent': parent_of.get(key)},
                    children=[entry(kid) for kid in kids],
                    with_children=bucket([request for kid in kids for request in grouped[kid]] + grouped[key]))

    total = len(requests)
    complete = sum(all(value is not None for value in request['usage'].values()) for request in requests)
    mapped = total - sum(request['stage'] == UNKNOWN for request in requests)
    data = dict(bucket(requests), schema=SCHEMA, basis=BASIS, input_tokens_basis=INPUT_BASIS,
                scope={'hosts': sorted({host for host, _ in grouped}),
                       'sessions': sorted({session for _, session in grouped}),
                       'parents': sorted({parent_of[key] for key in grouped if parent_of.get(key)}),
                       'children': sorted({session for _, session in grouped if session.startswith(reading.CHILD_SESSION_PREFIX)})},
                coverage={'requests_total': total, 'usage_complete': complete, 'usage_complete_ratio': complete / total,
                          'stage_mapped': mapped, 'stage_unmapped': total - mapped, 'stage_coverage_ratio': mapped / total,
                          'children_without_records': sorted({session for _, session in notes['children_without_records']})},
                by_session=[entry(key) for key in sorted(grouped)],
                by_model=groups(requests, 'model', 'model'),
                by_query_source=groups(requests, 'query', 'query_source'),
                by_stage=groups(requests, 'stage', 'stage'),
                observations=observe(requests, notes), source_paths=sorted(set(paths)))
    print(json.dumps(data, sort_keys=True, ensure_ascii=False))
    return 0


def collect(roots, hosts, named, everything, links):
    """Requests under the roots: those of the record files and those only the daily logs record, merged by request
    key; which session is whose child, the files read and what was left out."""
    notes = {'records_without_request_id': 0, 'duplicate_records_dropped': 0, 'conflicting_duplicates': 0, 'bad_lines': 0,
             'other': Counter(), 'empty': [], 'children_without_records': [], 'dropped': [], 'unattributed': 0}
    hits, paths, parent_of, missing = [], [], {}, []
    for root, host in zip(roots, hosts):
        rollout = root / 'cli' / 'rollout'
        if everything and not rollout.is_dir():
            raise Problem('rollout directory not found: ' + str(rollout), 1)
        chosen = sources(root, named, everything, links)
        for item in chosen:
            parent_of[(host, item['session'])] = item['parent']
            before = len(hits)
            for path, take, session in item['paths']:
                if not path.stat().st_size:
                    notes['empty'].append(str(path))
                    continue
                found, bad, others = read(path, take, session, host)
                paths.append(str(path))
                hits.extend(found)
                notes['bad_lines'] += bad
                notes['other'].update(others)
            if len(hits) == before and item['parent'] and not item['named']:
                notes['children_without_records'].append((host, item['session']))
        found, logged = logs_of(root, host, {item['session'] for item in chosen}, everything, notes)
        hits.extend(found)
        paths.extend(logged)
        # A session that only a log records has no directory to say whose child it is: the mapping may.
        for key in {(hit['host'], hit['session']) for hit in found} - set(parent_of):
            parent_of[key] = mapped_parent(key[1], links)
        placed = {(hit['host'], hit['session']) for hit in hits}
        missing.extend(missing_reason(root, item) for item in chosen
                       if item['named'] and (host, item['session']) not in placed)
    if missing:
        raise Problem('; '.join(missing), 1)
    if not hits:
        raise Problem('no request records under %s' % ', '.join(str(root) for root in roots), 1)
    return hits, parent_of, paths, notes


def unavailable(reason, code):
    """The object printed for a run that rolled nothing up; the reason also goes to stderr."""
    print(json.dumps({'basis': 'unavailable', 'reason': reason}, ensure_ascii=False))
    print(reason, file=sys.stderr)
    return code


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--session', action='append',
                        help='Session id, sess_<uuid> or sess_subagent_agent_<uuid>; repeatable. A main session brings its children')
    parser.add_argument('--all', action='store_true',
                        help='Every session that has records under the roots, and every child directory without records')
    parser.add_argument('--root', action='append',
                        help='Directory holding cli/rollout and cli/agents (default: ~/.zcode); repeatable, one per host')
    parser.add_argument('--host',
                        help='Host label of the single --root in the request key and the scope (default: the root path)')
    parser.add_argument('--map', action='append', help='JSON file that links sessions to stages (docs/COST.md); repeatable')
    parser.add_argument('--stage-cost', metavar='STAGE',
                        help='Print, instead of the rollup, the --cost file of stage-complete for stage STAGE: the '
                             'cumulative usage of the requests up to the stage boundary (docs/COST.md). Name exactly '
                             'one main session with --session')
    args = parser.parse_args()
    roots = [Path(value).expanduser() for value in (args.root or [str(Path.home() / '.zcode')])]
    named, everything = args.session or [], args.all
    odd = [session for session in named if not SESSION_ID.fullmatch(session)]
    if bool(named) == everything:
        return unavailable('Name sessions with --session or take every one with --all', 2)
    if odd:
        return unavailable('Not a session id with --session: %s (pass sess_<uuid> or sess_subagent_agent_<uuid>)'
                           % ', '.join(odd), 2)
    if args.host is not None and not args.host.strip():
        return unavailable('--host labels the root in the request key and the scope and must not be empty', 2)
    if args.host and len(roots) != 1:
        return unavailable('--host labels exactly one --root; %d given' % len(roots), 2)
    main = None
    if args.stage_cost and (everything or len(named) != 1 or named[0].startswith(reading.CHILD_SESSION_PREFIX)):
        return unavailable('--stage-cost reads one main session: name it alone with --session', 2)
    elif args.stage_cost:
        main = named[0]
    try:
        links = links_of(args.map or [])
        hits, parent_of, paths, notes = collect(roots, [args.host or str(root) for root in roots], named, everything, links)
        requests = unique(hits, notes)
        linked = {request['session'] for request in requests} & set(links)
        stage_windows = {session: windows(links[session], session, main is not None) for session in sorted(linked)}
        if main is not None and not any(name == args.stage_cost for _, _, name in stage_windows.get(main, [])):
            # The stage being completed opens at the latest boundary of the main session and of a session mapped to
            # its ledger, and closes now: the boundary recorded is the moment the requests were read at.
            ledger, until = links.get(main, {}).get('ledger'), time.time()
            for session in sorted(linked):
                if session == main or ledger and links[session].get('ledger') == ledger:
                    stage_windows[session] = with_pending(stage_windows[session], args.stage_cost, until)
    except Problem as exc:
        return unavailable(str(exc), exc.code)
    except OSError as exc:
        return unavailable('cannot read %s: %s' % (exc.filename, exc.strerror), 1)
    for request in requests:
        request['stage'] = stage_of(request['when'], stage_windows.get(request['session'], []))
    if args.stage_cost:
        explicit = any(stage.get('stage') == args.stage_cost for stage in links.get(main, {}).get('stages', []))
        found = stage_cost(requests, notes, main, args.stage_cost, stage_windows.get(main, []), explicit)
        if found is None:
            return unavailable('session %s has no window for stage %s: map its stages or complete it after an earlier '
                               'stage' % (main, args.stage_cost), 2)
        return found
    return rollup(requests, parent_of, paths, notes)


if __name__ == '__main__':
    sys.exit(main())
