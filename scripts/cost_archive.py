#!/usr/bin/env python3
"""Usage archive of the cost rollup: keep, under a directory of our own, what docs/COST.md needs to roll up after
the host has deleted its record files.

Reads ZCode's request records under --root exactly as scripts/cost_rollup.py reads them and writes nothing but the
field whitelist of docs/COST.md#用量留存归档 into --archive: no prompt, response, tool call, error text or header is
ever written. The host's files are only read. ZCode only; record layout checked on 3.8.1 (2026-12-17).

  archive  add every request under the root that is not archived yet; one batch per run that adds any
  verify   check every batch: digests, whitelist, nothing missing, nothing orphaned
  cleanup  remove the entries of the batches past their retention; the manifests and the log stay
  rollup   the JSON of docs/COST.md over the archive and, with --root, the live records, merged by request key
"""
import argparse
from collections import Counter
import contextlib
import datetime
import hashlib
import io
import json
import os
from pathlib import Path
import re
import sys
import time

sys.dont_write_bytecode = True  # Before the import: the cache file would be written while importing.
import cost_rollup
import zcode_reading as reading

SCHEMA = 'personal-coding/cost-archive/1'
MANIFEST = 'personal-coding/cost-archive-manifest/2'
VERIFY = 'personal-coding/cost-archive-verify/1'
CLEANUP = 'personal-coding/cost-archive-cleanup/1'
FIELDS = 'personal-coding/cost-archive-fields/1'
DEFAULT = Path.home() / '.local' / 'state' / 'personal-coding' / 'cost-archive'
RETENTION = 30  # Days; well past the three to five observation windows of one ticket.
DAY = 86400
LIMIT = 200  # Characters of one whitelisted text. The longest seen on the host is 41 (devbox, 2026-12-17).
HOST = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]{0,63}')
HEX = re.compile(r'[0-9a-f]{64}')
LOG = 'cleanup.jsonl'
ENTRIES, MANIFEST_SUFFIX = '.entries.jsonl', '.manifest.json'
# The free text of an entry: identifiers, a model, a query source and a finish reason.
TEXT = ('session', 'request', 'model', 'query', 'finish')
# What makes a request what it is: a record of the same key that differs in any of these is a conflict.
FACTS = ('when', 'model', 'query', 'attempt', 'finish', 'failed', 'usage')
ENTRY_KEYS = frozenset(('host', 'parent', 'place', 'record_sha256', *TEXT, *FACTS))
SOURCE_KEYS = frozenset(('path', 'size', 'sha256', 'modified_at', 'records', 'bad_lines', 'other_record_types',
                        'entries_added', 'entries_already_archived', 'records_not_taken'))
MANIFEST_KEYS = frozenset(('schema', 'fields', 'batch', 'host', 'root', 'created_at', 'retention_days', 'entries_file',
                          'entries_sha256', 'entries_count', 'sources', 'counts', 'duplicates'))
COUNT_KEYS = frozenset(('records_without_request_id', 'duplicate_records_dropped', 'conflicting_duplicates', 'empty_files',
                       'children_without_records'))
Problem = cost_rollup.Problem


def now():
    return datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def unavailable(reason, code):
    """The object printed for a run that did nothing; the reason also goes to stderr."""
    print(json.dumps({'basis': 'unavailable', 'reason': reason}, ensure_ascii=False))
    print(reason, file=sys.stderr)
    return code


def refused(action, problems):
    """Why nothing is done on an archive that does not verify."""
    return Problem('archive does not verify (%d problem(s)), nothing is %s: %s'
                   % (len(problems), action, '; '.join(problems[:5])), 1)


def blank_notes():
    """The counters cost_rollup.unique, observe and rollup read, as cost_rollup.collect starts them."""
    return {'records_without_request_id': 0, 'duplicate_records_dropped': 0, 'conflicting_duplicates': 0, 'bad_lines': 0,
            'other': Counter(), 'empty': [], 'children_without_records': [], 'dropped': [], 'unattributed': 0}


def counted(value):
    return type(value) is int and value >= 0


def scan(path, take, session, host):
    """What cost_rollup.read takes from one record file, each hit with the digest of its record line, and what the
    file was as read. The size and the digest cover the bytes that were parsed, no more, so a file the host is
    still appending to is taken as it was at that moment."""
    hits, others, bad = [], Counter(), 0
    whole, size = hashlib.sha256(), 0
    with open(path, 'rb') as stream:
        for order, line in enumerate(stream):
            whole.update(line)
            size += len(line)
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
                others[reading.text(record.get('type')) or cost_rollup.UNKNOWN] += 1
                continue
            hits.append(dict(found, host=host, place=(str(path), order),
                             record_sha256=hashlib.sha256(line.rstrip(b'\r\n')).hexdigest()))
    modified = datetime.datetime.fromtimestamp(path.stat().st_mtime, datetime.timezone.utc)
    return hits, {'path': str(path), 'size': size, 'sha256': whole.hexdigest(),
                  'modified_at': modified.strftime('%Y-%m-%dT%H:%M:%SZ'), 'records': len(hits), 'bad_lines': bad,
                  'other_record_types': dict(sorted(others.items()))}


def harvest(root, host, named, everything, links, notes):
    """The requests under one root, taken as cost_rollup.collect takes them: those of the record files and those
    only the daily logs record; what every source file was as read; and which session is whose child. A named
    session that brought nothing is no error here: the archive may hold it."""
    rollout = root / 'cli' / 'rollout'
    if everything and not rollout.is_dir():
        raise Problem('rollout directory not found: %s' % rollout, 1)
    hits, sources, parents, selected = [], [], {}, set()
    for chosen in cost_rollup.sources(root, named, everything, links):
        selected.add(chosen['session'])
        parents[(host, chosen['session'])] = chosen['parent']
        before = len(hits)
        for path, take, session in chosen['paths']:
            if not path.stat().st_size:
                notes['empty'].append(str(path))
                continue
            found, source = scan(path, take, session, host)
            hits.extend(found)
            sources.append(source)
            notes['bad_lines'] += source['bad_lines']
            notes['other'].update(source['other_record_types'])
        if len(hits) == before and not chosen['named'] and chosen['parent']:
            notes['children_without_records'].append((host, chosen['session']))
    # The other events of a log are not record types: only its lines that cannot be parsed are counted here.
    for path in cost_rollup.logs(root):
        found, source = scan(path, cost_rollup.log_request, None, host)
        sources.append(source)
        notes['bad_lines'] += source['bad_lines']
        for hit in found:
            if hit['session'] is None:
                notes['unattributed'] = (notes['unattributed'] or 0) + 1
            elif everything or hit['session'] in selected:
                hits.append(hit)
    return hits, sources, parents


def entry_of(hit, parent):
    """The archived form of one hit: the whitelist and nothing else. None for a hit that cannot be an entry: one
    whose text is too long to be a name or a reason (LIMIT characters), which is content, or one whose session is not
    a session id; the archive counts it and leaves it where it is."""
    if any(isinstance(hit[name], str) and len(hit[name]) > LIMIT for name in TEXT):
        return None
    if not isinstance(hit['session'], str) or not cost_rollup.SESSION_ID.fullmatch(hit['session']):
        return None
    # place as a list, the form the file holds: a hit carries a tuple.
    return dict({name: hit[name] for name in ENTRY_KEYS - {'parent', 'place'}}, place=list(hit['place']), parent=parent)


def key_of(entry):
    """The request key of cost_rollup.unique: host, session and request id, or the place of the record in its file
    where it carries no id."""
    return entry['host'], entry['session'], entry['request'] or tuple(entry['place'])


def shape_problem(entry, host):
    """Why one archived entry is not a whitelisted request; None when it is."""
    if not isinstance(entry, dict):
        return 'is not an object'
    stray = set(entry) ^ ENTRY_KEYS
    if stray:
        return 'has keys outside the whitelist or lacks one: %s' % ', '.join(sorted(map(str, stray)))
    if entry['host'] != host:
        return 'is filed under host %r, not %r' % (entry['host'], host)
    for name in TEXT:
        value = entry[name]
        if value is not None and (not isinstance(value, str) or len(value) > LIMIT):
            return '%s is not a text of at most %d characters' % (name, LIMIT)
        if value is None and name not in ('request', 'finish'):
            return '%s is missing' % name
    if not cost_rollup.SESSION_ID.fullmatch(entry['session']):
        return 'session is not a session id'
    if entry['parent'] is not None and (not isinstance(entry['parent'], str) or not cost_rollup.SESSION_ID.fullmatch(entry['parent'])):
        return 'parent is neither a session id nor null'
    if entry['when'] is not None and type(entry['when']) not in (int, float):
        return 'when is not a moment'
    if entry['attempt'] is not None and not counted(entry['attempt']):
        return 'attempt is not a count'
    if type(entry['failed']) is not bool:
        return 'failed is not a flag'
    box = entry['usage']
    if not isinstance(box, dict) or set(box) != {name for name, _ in cost_rollup.FIELDS}:
        return 'usage does not have exactly the five count fields'
    if any(value is not None and not counted(value) for value in box.values()):
        return 'usage has a value that is not a count'
    place = entry['place']
    if not isinstance(place, list) or len(place) != 2 or not isinstance(place[0], str) or not counted(place[1]):
        return 'place is not a file and a line'
    if not isinstance(entry['record_sha256'], str) or not HEX.fullmatch(entry['record_sha256']):
        return 'record_sha256 is not a sha256'
    return None


def read_entries(path, host):
    """The entries of one entries file, each checked against the whitelist, with the sha256 of the whole file; a
    Problem for the first line or entry that is not one, naming the file and the line."""
    entries, whole = [], hashlib.sha256()
    with open(path, 'rb') as stream:
        for order, line in enumerate(stream):
            whole.update(line)
            try:
                entry = json.loads(line)
            except ValueError as exc:
                raise Problem('%s line %d is not JSON: %s' % (path, order + 1, exc), 1) from exc
            wrong = shape_problem(entry, host)
            if wrong:
                raise Problem('%s line %d %s' % (path, order + 1, wrong), 1)
            entries.append(entry)
    return entries, whole.hexdigest()


def manifest_problem(manifest, host, name):
    """Why a manifest cannot be trusted; None when it has the shape this version writes."""
    where = 'manifest of batch %s of host %s' % (name, host)
    if not isinstance(manifest, dict) or set(manifest) != MANIFEST_KEYS:
        return where + ' does not have exactly the manifest keys'
    if manifest['schema'] != MANIFEST:
        return where + ' has schema %r, not %r' % (manifest['schema'], MANIFEST)
    if manifest['fields'] != FIELDS:
        return where + ' was written with the field whitelist %r, which this version does not know' % manifest['fields']
    if (manifest['host'], manifest['batch'], manifest['entries_file']) != (host, name, name + ENTRIES):
        return where + ' does not name its own host, batch and entries file'
    if not counted(manifest['entries_count']):
        return where + ' has an entries count that is not a number from 0 up'
    if type(manifest['retention_days']) is not int or manifest['retention_days'] < RETENTION:
        return where + ' keeps its batch for less than %d days' % RETENTION
    if not isinstance(manifest['entries_sha256'], str) or not HEX.fullmatch(manifest['entries_sha256']):
        return where + ' has no sha256 for its entries file'
    if cost_rollup.moment(manifest['created_at']) is None:
        return where + ' has no creation moment'
    sources, counts = manifest['sources'], manifest['counts']
    if not isinstance(sources, list) or any(not isinstance(source, dict) or set(source) != SOURCE_KEYS
                                            for source in sources):
        return where + ' has sources that are not objects with the source keys'
    if not isinstance(counts, dict) or set(counts) != COUNT_KEYS:
        return where + ' has no counts object with the count keys'
    if not isinstance(manifest['duplicates'], list):
        return where + ' has no list of the records its run dropped as duplicates'
    if not isinstance(manifest['root'], str) or not manifest['root']:
        return where + ' has no root its records were read from'
    for item in manifest['duplicates']:
        if (not isinstance(item, list) or len(item) != 5 or item[0] != host or not isinstance(item[1], str)
                or len(item[1]) > LIMIT or (item[2] is not None and (not isinstance(item[2], str) or len(item[2]) > LIMIT))
                or not isinstance(item[3], list) or len(item[3]) != 2 or not isinstance(item[3][0], str)
                or not counted(item[3][1]) or type(item[4]) is not bool):
            return where + ' has a duplicate that is not a host, a session, a request, a place and a flag'
    for source in sources:
        # What scan returns of one file; a request it holds is either taken, archived already, passed over or dropped
        # as a duplicate, so the three account for at most the records.
        if (not isinstance(source['path'], str) or not source['path']
                or any(not counted(source[name]) for name in ('size', 'records', 'bad_lines', 'entries_added',
                                                                'entries_already_archived', 'records_not_taken'))
                or source['records'] < source['entries_added'] + source['entries_already_archived'] + source['records_not_taken']
                or not isinstance(source['sha256'], str) or not HEX.fullmatch(source['sha256'])
                or cost_rollup.moment(source['modified_at']) is None
                or not isinstance(source['other_record_types'], dict)
                or any(not isinstance(kind, str) or not counted(number) for kind, number in source['other_record_types'].items())):
            return where + ' has a source that is not a path, a size, a sha256, a moment, the counts of its records and named counts'
    if (any(not counted(counts[name]) for name in ('records_without_request_id', 'duplicate_records_dropped', 'conflicting_duplicates'))
            or counts['conflicting_duplicates'] > counts['duplicate_records_dropped']
            or not isinstance(counts['empty_files'], list)
            or any(not isinstance(path, str) or not path for path in counts['empty_files'])
            or not isinstance(counts['children_without_records'], list)
            or any(not (isinstance(item, list) and len(item) == 3 and item[0] == host
                        and cost_rollup.SESSION_ID.fullmatch(item[1])
                        and (item[2] is None or cost_rollup.SESSION_ID.fullmatch(item[2])))
                   for item in counts['children_without_records'])):
        return where + (' has counts that are not numbers from 0 up, a list of empty files and a list of the host, '
                        'a child session and its parent')
    return None


def mode_problem(path):
    """Why others can reach a file or directory of the archive; None when they cannot."""
    mode = path.stat().st_mode & 0o777
    if mode & 0o077:
        return '%s %s is open to group or others (mode %03o)' % ('directory' if path.is_dir() else 'file', path, mode)
    return None


def cleanup_records(path, problems):
    """The records of the cleanup log; a line that is not one is a problem."""
    records = []
    with open(path, 'rb') as stream:
        for order, line in enumerate(stream):
            try:
                record = json.loads(line)
            except ValueError as exc:
                problems.append('%s line %d is not JSON: %s' % (path, order + 1, exc))
                continue
            if not isinstance(record, dict) or not all(isinstance(record.get(name), str)
                                                       for name in ('host', 'batch', 'entries_sha256')):
                problems.append('%s line %d is not a cleanup record' % (path, order + 1))
                continue
            records.append(record)
    return records


def inspect_host(folder, records, problems):
    """The batches of one host directory, each with the state of its entries file: present and as its manifest says,
    cleaned by a logged cleanup, or the subject of a problem (broken, missing)."""
    host, batches = folder.name, folder / 'batches'
    if not batches.is_dir():
        if any(folder.iterdir()):
            problems.append('host directory %s has no batches directory' % folder)
        return []
    wrong = mode_problem(batches)
    if wrong:
        problems.append(wrong)
    manifests, entries = {}, {}
    for path in sorted(batches.iterdir()):
        if path.is_file() and path.name.endswith(MANIFEST_SUFFIX):
            manifests[path.name[:-len(MANIFEST_SUFFIX)]] = path
        elif path.is_file() and path.name.endswith(ENTRIES):
            entries[path.name[:-len(ENTRIES)]] = path
        else:
            problems.append('unexpected file in %s: %s' % (batches, path.name))
    found = []
    for name, path in manifests.items():
        wrong = mode_problem(path)  # The manifest names the files and the digest: as private as the entries.
        if wrong:
            problems.append(wrong)
        try:
            manifest = json.loads(path.read_text(encoding='utf-8'))
        except (OSError, ValueError) as exc:
            problems.append('manifest cannot be read: %s: %s' % (path, exc))
            continue
        wrong = manifest_problem(manifest, host, name)
        if wrong:
            problems.append(wrong)
            continue
        batch = {'host': host, 'batch': name, 'created_at': manifest['created_at'],
                 'retention_days': manifest['retention_days'], 'entries_count': manifest['entries_count'],
                 'manifest': manifest, 'entries': entries.get(name), 'state': 'present'}
        if name in entries:
            try:
                taken, digest = read_entries(entries[name], host)
            except Problem as exc:
                problems.append(str(exc))
                batch['state'] = 'broken'
            else:
                if digest != manifest['entries_sha256']:
                    problems.append('entries file %s does not have the sha256 its manifest records' % entries[name])
                    batch['state'] = 'broken'
                elif len(taken) != manifest['entries_count']:
                    problems.append('entries file %s holds %d entries, its manifest says %d'
                                    % (entries[name], len(taken), manifest['entries_count']))
                    batch['state'] = 'broken'
            wrong = mode_problem(entries[name])
            if wrong:
                problems.append(wrong)
        elif any((record['host'], record['batch'], record['entries_sha256'])
                 == (host, name, manifest['entries_sha256']) for record in records):
            batch['state'] = 'cleaned'
        else:
            problems.append('entries file missing: %s (no cleanup record stands for batch %s of host %s)'
                            % (batches / (name + ENTRIES), name, host))
            batch['state'] = 'missing'
        found.append(batch)
    for name, path in entries.items():
        if name not in manifests:
            problems.append('entries file without a manifest: %s' % path)
    return found


def inspect(store, must_exist):
    """Every batch of the archive with the state of its entries file, and what is wrong with the archive. No
    problem means every entries file is as its manifest says or a cleanup record stands for its absence, every
    file is accounted for, and nothing is open to group or others."""
    problems, batches, records = [], [], []
    if not store.is_dir():
        if must_exist or store.exists():
            problems.append('archive is not a directory: %s' % store if store.exists() else 'archive not found: %s' % store)
        return problems, batches, records
    wrong = mode_problem(store)
    if wrong:
        problems.append(wrong)
    log = store / LOG
    if log.is_file():
        wrong = mode_problem(log)
        if wrong:
            problems.append(wrong)
        records = cleanup_records(log, problems)
    elif log.exists():
        problems.append('%s is not a file' % log)
    for path in sorted(store.iterdir()):
        if path.name == LOG:
            continue
        if not path.is_dir() or not HOST.fullmatch(path.name):
            problems.append('unexpected entry in the archive: %s' % path)
            continue
        wrong = mode_problem(path)
        if wrong:
            problems.append(wrong)
        batches.extend(inspect_host(path, records, problems))
    for record in records:
        if not any((batch['host'], batch['batch']) == (record['host'], record['batch']) for batch in batches):
            problems.append('cleanup record for a batch that has no manifest: host %s, batch %s'
                            % (record['host'], record['batch']))
    return problems, batches, records


def make_private(path):
    """A directory of the archive: made with 0700 where absent, closed again where it is open."""
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.chmod(0o700)


def write_new(path, data):
    """A file of the archive that only the user can read; it must not exist yet."""
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, 'wb') as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())


def sync(folder):
    """What the directory lists is on disk before anything is built on it."""
    descriptor = os.open(folder, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def counts_of(notes, parents):
    """What a manifest keeps of what the run saw besides the requests it took."""
    return {'records_without_request_id': notes['records_without_request_id'],
            'duplicate_records_dropped': notes['duplicate_records_dropped'],
            'conflicting_duplicates': notes['conflicting_duplicates'],
            'empty_files': sorted(set(notes['empty'])),
            'children_without_records': sorted(([host, session, parents.get((host, session))]
                                                for host, session in notes['children_without_records']),
                                               key=lambda item: (item[0], item[1]))}


def duplicates_of(notes):
    """What cost_rollup.unique dropped because another record holds the same request, each by the request it belongs
    to and its own place in its file: what lets a rollup count a record that two batches both saw only once."""
    return [[host, session, request if isinstance(request, str) else None, [place[0], place[1]], conflicting]
            for (host, session, request), place, conflicting in notes['dropped']]


def write_batch(store, host, root, entries, sources, counts, duplicates, retention):
    """One batch on disk, named by its moment and the digest of its entries: the entries first, the manifest that
    claims them last. A run that dies in between leaves an entries file no manifest claims, which verify reports,
    and never a manifest without its entries."""
    data = ''.join(json.dumps(entry, sort_keys=True, ensure_ascii=False) + '\n' for entry in entries).encode('utf-8')
    digest = hashlib.sha256(data).hexdigest()
    batch = '%s-%s' % (time.strftime('%Y%m%dT%H%M%SZ', time.gmtime()), digest[:12])
    folder = store / host / 'batches'
    write_new(folder / ('.' + batch + '.tmp'), data)
    os.replace(folder / ('.' + batch + '.tmp'), folder / (batch + ENTRIES))
    manifest = dict(schema=MANIFEST, fields=FIELDS, batch=batch, host=host, root=str(root), created_at=now(),
                    retention_days=retention, entries_file=batch + ENTRIES, entries_sha256=digest,
                    entries_count=len(entries), sources=sources, counts=counts, duplicates=duplicates)
    write_new(folder / (batch + MANIFEST_SUFFIX),
              (json.dumps(manifest, sort_keys=True, ensure_ascii=False) + '\n').encode('utf-8'))
    sync(folder)
    return {'batch': batch, 'entries_file': str(folder / (batch + ENTRIES)), 'entries_sha256': digest}


def take_requests(args):
    """archive: the requests under the root that the archive does not hold yet, as one batch."""
    store, host = Path(args.archive).expanduser(), args.host
    retention = RETENTION if args.retention_days is None else args.retention_days
    if not HOST.fullmatch(host):
        return unavailable('--host is a label of letters, digits, dots, underscores and hyphens, at most 64 of '
                           'them, not %r' % host, 2)
    if retention < RETENTION:
        return unavailable('--retention-days keeps a batch for at least %d days, not %d' % (RETENTION, retention), 2)
    root = Path(args.root).expanduser().resolve()
    try:
        if not (root / 'cli' / 'rollout').is_dir():
            raise Problem('rollout directory not found: %s' % (root / 'cli' / 'rollout'), 1)
        for path in (store, store / host, store / host / 'batches'):
            make_private(path)
        problems, batches, _ = inspect(store, must_exist=False)
        if problems:
            raise refused('added', problems)
        existing = {}
        for batch in batches:
            if batch['state'] == 'present':
                for taken in read_entries(batch['entries'], batch['host'])[0]:
                    existing[key_of(taken)] = taken
        notes = blank_notes()
        hits, sources, parents = harvest(root, host, [], True, {}, notes)
        requests = cost_rollup.unique(hits, notes)
        if not requests:
            raise Problem('no request records under %s' % root, 1)
        added, again, conflicts = [], 0, []
        added_by, again_by, untaken, unusable = Counter(), Counter(), Counter(), []
        for hit in requests:
            entry = entry_of(hit, parents.get((host, hit['session'])))
            where = hit['place'][0]
            if entry is None:
                untaken[where] += 1
                continue
            wrong = shape_problem(entry, host)
            if wrong:  # Not reachable through a hit of cost_rollup: kept so that no batch can fail verify by design.
                unusable.append('%s/%s/%s %s' % (entry['host'], entry['session'], entry['request'] or 'line %d' % entry['place'][1], wrong))
                continue
            if key_of(entry) not in existing:
                added.append(entry)
                added_by[where] += 1
            elif all(existing[key_of(entry)][name] == entry[name] for name in FACTS):
                again += 1
                again_by[where] += 1
            else:
                conflicts.append(entry)
        if conflicts:
            named = ', '.join('%s/%s/%s' % (item['host'], item['session'], item['request'] or 'line %d' % item['place'][1])
                              for item in conflicts[:5])
            raise Problem('%d request(s) are archived already with other values, nothing is added: %s'
                          % (len(conflicts), named), 3)
        if unusable:
            raise Problem('%d request(s) are not whitelisted requests, nothing is added: %s'
                          % (len(unusable), '; '.join(unusable[:5])), 1)
        for source in sources:
            source.update(entries_added=added_by[source['path']], entries_already_archived=again_by[source['path']],
                          records_not_taken=untaken[source['path']])
        report = dict(schema=SCHEMA, archive=str(store), host=host, root=str(root), retention_days=retention, batch=None,
                      entries_added=len(added), entries_already_archived=again, sources=sources,
                      counts=counts_of(notes, parents))
        if added:
            report.update(write_batch(store, host, root, added, sources, counts_of(notes, parents),
                                      duplicates_of(notes), retention))
        print(json.dumps(report, sort_keys=True, ensure_ascii=False))
        return 0
    except Problem as exc:
        return unavailable(str(exc), exc.code)
    except OSError as exc:
        return unavailable('cannot read or write %s: %s' % (exc.filename, exc.strerror), 1)


def check(args):
    """verify: every batch of the archive with the state of its entries file, and the problems, if any."""
    store = Path(args.archive).expanduser()
    try:
        problems, batches, records = inspect(store, must_exist=True)
    except OSError as exc:
        return unavailable('cannot read %s: %s' % (exc.filename, exc.strerror), 1)
    print(json.dumps(dict(schema=VERIFY, archive=str(store), ok=not problems, problems=problems,
                          cleanup_records=len(records),
                          batches=[{name: batch[name] for name in ('host', 'batch', 'created_at', 'retention_days',
                                                                   'entries_count', 'state')}
                                   for batch in batches]), sort_keys=True, ensure_ascii=False))
    return 1 if problems else 0


def clean(args):
    """cleanup: the entries of the batches past their retention, each logged before it is removed."""
    store = Path(args.archive).expanduser()
    if args.host is not None and not HOST.fullmatch(args.host):
        return unavailable('--host is a label of letters, digits, dots, underscores and hyphens, not %r' % args.host, 2)
    try:
        problems, batches, _ = inspect(store, must_exist=True)
        if problems:
            raise refused('removed from', problems)
        moment = time.time()
        expired = [batch for batch in batches
                   if batch['state'] == 'present' and (args.host is None or batch['host'] == args.host)
                   and moment >= cost_rollup.moment(batch['created_at']) + batch['retention_days'] * DAY]
        removed = []
        if not args.dry_run:
            make_private(store)
            for batch in expired:
                manifest = batch['manifest']
                record = dict(schema=CLEANUP, at=now(), host=batch['host'], batch=batch['batch'],
                              entries_file=manifest['entries_file'], entries_sha256=manifest['entries_sha256'],
                              entries_count=manifest['entries_count'], batch_created_at=batch['created_at'],
                              retention_days=batch['retention_days'])
                descriptor = os.open(store / LOG, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
                with os.fdopen(descriptor, 'ab') as stream:
                    stream.write((json.dumps(record, sort_keys=True) + '\n').encode('utf-8'))
                    stream.flush()
                    os.fsync(stream.fileno())
                # Logged first: a file still there with its record only means the removal did not finish, and the
                # next cleanup takes it again.
                batch['entries'].unlink()
                removed.append(record)
            if removed:
                sync(store)
        print(json.dumps(dict(schema=CLEANUP, archive=str(store), dry_run=args.dry_run,
                              expired=[batch['batch'] for batch in expired], removed=removed),
                         sort_keys=True, ensure_ascii=False))
        return 0
    except Problem as exc:
        return unavailable(str(exc), exc.code)
    except OSError as exc:
        return unavailable('cannot read or write %s: %s' % (exc.filename, exc.strerror), 1)


def rolled(args):
    """rollup: the JSON of docs/COST.md over the archive and the live records under --root, merged by request key."""
    store = Path(args.archive).expanduser()
    named, everything = args.session or [], bool(args.all)
    odd = [session for session in named if not cost_rollup.SESSION_ID.fullmatch(session)]
    roots = [Path(args.root).expanduser().resolve()] if args.root else []
    if bool(named) == everything:
        return unavailable('Name sessions with --session or take every one with --all', 2)
    if odd:
        return unavailable('Not a session id with --session: %s (pass sess_<uuid> or sess_subagent_agent_<uuid>)'
                           % ', '.join(odd), 2)
    if roots and (args.host is None or len(roots) != 1):
        return unavailable('--root takes one live root and needs --host, the label its archive was written under: '
                           'a request is one per label', 2)
    if args.host is not None and not HOST.fullmatch(args.host):
        return unavailable('--host is a label of letters, digits, dots, underscores and hyphens, not %r' % args.host, 2)
    try:
        problems, batches, _ = inspect(store, must_exist=True)
        if problems:
            raise refused('rolled up', problems)
        links = cost_rollup.links_of(args.map or [])
        read = [(batch, read_entries(batch['entries'], batch['host'])[0])
                for batch in batches if batch['state'] == 'present']
        chosen = set(named)
        for _, entries in read:  # A child archived under a named parent comes along.
            chosen.update(taken['session'] for taken in entries if taken['parent'] in named)
        chosen.update(session for session, link in links.items()
                      if session.startswith(reading.CHILD_SESSION_PREFIX) and link['parent'] in named)
        if everything:
            chosen.update(taken['session'] for _, entries in read for taken in entries)
        notes, hits, paths, parents = blank_notes(), [], [], {}
        notes['unattributed'] = None  # No batch keeps it: unknown without a live root.
        dropped = {}  # The place of a record dropped as a duplicate: its request, and whether the usages differ.
        for batch, entries in read:
            counts = batch['manifest']['counts']
            # What each batch saw is in its manifest; here a record counts once over every batch that saw it.
            for host, session, request, place, conflicting in batch['manifest']['duplicates']:
                if everything or session in chosen:
                    seen = (host, place[0], place[1])
                    dropped[seen] = ((host, session, request), dropped.get(seen, (None, False))[1] or conflicting)
            if everything:
                notes['empty'].extend(counts['empty_files'])
            notes['children_without_records'].extend(
                (host, session) for host, session, parent in counts['children_without_records']
                if everything or parent in named)
            if not any(taken['session'] in chosen for taken in entries):
                continue
            paths.append(str(batch['entries']))
            for taken in entries:
                if taken['session'] not in chosen:
                    continue
                key = (taken['host'], taken['session'])
                if taken['parent'] or key not in parents:
                    parents[key] = taken['parent']
                hits.append(dict(taken, place=tuple(taken['place'])))
        for key, parent in list(parents.items()):
            if parent is None and key[1] in links:
                parents[key] = cost_rollup.mapped_parent(key[1], links)
        for root in roots:
            notes['unattributed'] = 0  # What the live logs hold is known as they are read.
            found, sources, live = harvest(root, args.host, named, everything, links, notes)
            hits.extend(found)
            paths.extend(source['path'] for source in sources)
            parents.update({key: parent for key, parent in live.items() if parent})
        requests = cost_rollup.unique(hits, notes)
        # The same over the live root: a record that a batch already dropped is not a new one.
        for key, place, conflicting in notes['dropped']:
            seen = (key[0], place[0], place[1])
            dropped[seen] = (key, dropped.get(seen, (None, False))[1] or conflicting)
        notes['dropped'] = [(key, (path, line), flag) for (_, path, line), (key, flag) in dropped.items()]
        notes['duplicate_records_dropped'] = len(dropped)
        notes['conflicting_duplicates'] = sum(flag for _, flag in dropped.values())
        found = {request['session'] for request in requests}
        missing = [session for session in named if session not in found]
        if missing:
            raise Problem('no request records for session %s under %s or in the archive %s'
                          % (', '.join(missing), ', '.join(map(str, roots)) or 'no live root', store), 1)
        if not requests:
            raise Problem('no request records in the archive %s%s'
                          % (store, ' or under %s' % roots[0] if roots else ''), 1)
        linked = found & set(links)
        windows = {session: cost_rollup.windows(links[session], session) for session in sorted(linked)}
        for request in requests:
            request['stage'] = cost_rollup.stage_of(request['when'], windows.get(request['session'], []))
        with contextlib.redirect_stdout(io.StringIO()) as printed:  # rollup prints the JSON of docs/COST.md itself
            cost_rollup.rollup(requests, parents, paths, notes)
        data = json.loads(printed.getvalue())
        # The sources compared with the live root are those of its host: a path of another host is another machine's
        # file, and the same path under it says nothing about what is still under --root. Every batch read is summed.
        compared = [batch for batch, _ in read if args.host is None or batch['host'] == args.host]
        sources = sorted({source['path'] for batch in compared for source in batch['manifest']['sources']})
        live = sum(Path(path).is_file() for path in sources) if roots else None
        data['archive'] = {
            'basis': 'Requests of every batch whose entries file verified, merged with the records under --root by '
                     '(host, session, request id), or by the place of the record where it carries no id; a request '
                     'in both is counted once. hosts, batches, entries and records_not_taken are over every batch '
                     'read, whatever its host. sources_archived, sources_still_live and sources_rotated are over the '
                     'batches of --host where it is given and over every batch read otherwise: sources_still_live and '
                     'sources_rotated compare the archived source files with a live root and are null without one. '
                     'duplicate_records_dropped and conflicting_duplicates are taken over every batch read and the '
                     'live root together: a record dropped because another record holds its request counts once, '
                     'however many batches saw it; its place is in the duplicates of each manifest that saw it, and '
                     'the counts of a manifest are what its own run saw. conflicting_requests names the requests '
                     'whose records disagree on usage; the '
                     'first complete record is the one summed and nothing is averaged. The bad lines and the other '
                     'record types seen when archiving, and the records not taken for text over the limit, are in the '
                     'manifests.',
            'root': str(store), 'hosts': sorted({batch['host'] for batch, _ in read}), 'batches': len(read),
            'entries': sum(len(entries) for _, entries in read), 'sources_archived': len(sources),
            'sources_still_live': live, 'sources_rotated': None if live is None else len(sources) - live,
            'records_not_taken': sum(source['records_not_taken'] for batch, _ in read
                                     for source in batch['manifest']['sources'])}
        print(json.dumps(data, sort_keys=True, ensure_ascii=False))
        return 0
    except Problem as exc:
        return unavailable(str(exc), exc.code)
    except OSError as exc:
        return unavailable('cannot read %s: %s' % (exc.filename, exc.strerror), 1)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    where = argparse.ArgumentParser(add_help=False)
    where.add_argument('--archive', default=DEFAULT,
                       help='Directory of the archive (default: ~/.local/state/personal-coding/cost-archive)')
    commands = parser.add_subparsers(dest='command', required=True)
    take = commands.add_parser('archive', parents=[where], help='Add every request under the root that is not archived yet')
    take.add_argument('--root', default=Path.home() / '.zcode',
                      help='Directory holding cli/rollout and cli/agents (default: ~/.zcode); only read')
    take.add_argument('--host', required=True,
                      help='Label of the root, [A-Za-z0-9._-]: its batches live under it and it is part of the request key')
    take.add_argument('--retention-days', type=int,
                      help='Days the batch is kept before cleanup takes its entries, %d or more (default: %d)'
                           % (RETENTION, RETENTION))
    commands.add_parser('verify', parents=[where], help='Check every batch; exit 1 on anything damaged, missing or orphaned')
    clear = commands.add_parser('cleanup', parents=[where],
                                help='Take the entries of the batches past their retention; the manifests and the log stay')
    clear.add_argument('--host', help='Only the batches of this host')
    clear.add_argument('--dry-run', action='store_true', help='Name what would be taken and take nothing')
    total = commands.add_parser('rollup', parents=[where],
                                help='The cost rollup JSON of docs/COST.md over the archive and the live records')
    total.add_argument('--session', action='append',
                       help='Session id, sess_<uuid> or sess_subagent_agent_<uuid>; repeatable. A main session brings its children')
    total.add_argument('--all', action='store_true', help='Every session that the archive holds')
    total.add_argument('--root', help='One live directory holding cli/rollout and cli/agents, merged with the archive by request key')
    total.add_argument('--host', help='The label the archive of --root was written under; required with --root. '
                                      'The archived sources are counted for this host alone where it is given')
    total.add_argument('--map', action='append', help='JSON file that links sessions to stages (docs/COST.md); repeatable')
    args = parser.parse_args()
    return {'archive': take_requests, 'verify': check, 'cleanup': clean, 'rollup': rolled}[args.command](args)


if __name__ == '__main__':
    sys.exit(main())
