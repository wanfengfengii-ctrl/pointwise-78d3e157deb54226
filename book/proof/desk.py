from book.common import Problem, decode, encode, fields, identifier, request_json
from book.proof.dispatch import ProofOperation, match_operation_request, read_operation, record_operation
from book.proof.opening import read_opening

NOTICE_KIND = 'notice'
_ENTRY_COUNT = 2


def init_desk_schema(db):
    db.execute('''CREATE TABLE IF NOT EXISTS continuation_installs (
        continuation TEXT PRIMARY KEY,
        proof TEXT NOT NULL REFERENCES openings(proof),
        grant TEXT NOT NULL
    )''')
    db.execute('''CREATE TABLE IF NOT EXISTS continuation_notices (
        continuation TEXT NOT NULL,
        ordinal INTEGER NOT NULL,
        op TEXT NOT NULL UNIQUE,
        packet TEXT NOT NULL,
        PRIMARY KEY (continuation, ordinal)
    )''')
    db.execute('''CREATE TABLE IF NOT EXISTS continuation_cuts (
        continuation TEXT PRIMARY KEY,
        evidence TEXT NOT NULL
    )''')


def _read_install(db, continuation):
    row = db.execute('SELECT proof, grant FROM continuation_installs WHERE continuation = ?',
                     (continuation,)).fetchone()
    if row is None:
        return None
    return row['proof'], decode(row['grant'])


def install_continuation(db, continuation, formal_url):
    try:
        status, grant = request_json(formal_url, f'/continuations/{continuation}/grant', 'GET')
    except (OSError, ValueError) as error:
        raise Problem('formal_unavailable', 503) from error
    if status != 200:
        raise Problem(grant['reason'], status, **grant.get('details', {}))
    proof = grant['proof']
    opening = read_opening(db, proof)
    if opening.round_id != grant['front']:
        raise Problem('continuation_conflict', 409)
    existing = _read_install(db, continuation)
    if existing is not None:
        if encode(existing[1]) != encode(grant):
            raise Problem('continuation_conflict', 409)
        return grant
    db.execute('INSERT INTO continuation_installs VALUES (?, ?, ?)', (continuation, proof, encode(grant)))
    return grant


def _read_desk_notice(db, continuation, ordinal):
    row = db.execute('SELECT op, packet FROM continuation_notices WHERE continuation = ? AND ordinal = ?',
                     (continuation, ordinal)).fetchone()
    if row is None:
        return None
    return row['op'], decode(row['packet'])


def issue_notice(db, raw):
    fields(raw, ('kind', 'continuation', 'proof', 'op', 'entry', 'text'))
    if raw['kind'] != NOTICE_KIND:
        raise Problem('unknown_operation_kind')
    continuation = identifier(raw['continuation'], 'continuation')
    proof = identifier(raw['proof'], 'proof')
    op = identifier(raw['op'], 'op')
    entry = identifier(raw['entry'], 'entry')

    existing = read_operation(db, op)
    if existing:
        return match_operation_request(existing, raw)

    installed = _read_install(db, continuation)
    if installed is None:
        raise Problem('unknown_continuation', 404, continuation=continuation)
    installed_proof, grant = installed
    if installed_proof != proof:
        raise Problem('proof_conflict', 409)
    opening = read_opening(db, proof)
    entries = grant['entries']
    if entry not in entries:
        raise Problem('unknown_continuation_entry', 404, entry=entry)
    ordinal = entries.index(entry) + 1
    if ordinal > 1 and _read_desk_notice(db, continuation, ordinal - 1) is None:
        raise Problem('notice_out_of_order', 409, ordinal=ordinal)
    occupied = _read_desk_notice(db, continuation, ordinal)
    if occupied is not None:
        raise Problem('continuation_conflict', 409)

    text = raw['text']
    if text is not None:
        if not isinstance(text, str) or not text:
            raise Problem('invalid_text', 422, field='text')
        if '\n' in text or '\r' in text:
            raise Problem('text_not_single_line', 422)
        fixed_texts = {item['entry']: item['text']
                       for page in opening.fixed['pages'] for column in page['columns']
                       for item in column['entries']}
        expected = fixed_texts.get(entry)
        if expected is None or len(text) != len(expected):
            raise Problem('text_length_mismatch', 422, entry=entry)

    data = {'continuation': continuation, 'ordinal': ordinal, 'entry': entry, 'text': text}
    packet = {
        'version': 1,
        'round': opening.round_id,
        'proof': opening.proof,
        'station': opening.station,
        'op': op,
        'kind': NOTICE_KIND,
        'data': data,
    }
    operation = ProofOperation(raw, packet)
    record_operation(db, operation)
    db.execute('INSERT INTO continuation_notices VALUES (?, ?, ?, ?)',
               (continuation, ordinal, op, encode(packet)))
    return operation


def _signed_prefix(db, continuation):
    cutoff = 0
    for ordinal in range(1, _ENTRY_COUNT + 1):
        if _read_desk_notice(db, continuation, ordinal) is None:
            break
        cutoff = ordinal
    return cutoff


def desk_cut(db, continuation, raw):
    fields(raw, ('request',))
    if raw['request'] != 'divide':
        raise Problem('invalid_cut_request', 422)
    installed = _read_install(db, continuation)
    if installed is None:
        raise Problem('unknown_continuation', 404, continuation=continuation)
    proof, grant = installed
    if grant['policy'] != 'proof':
        raise Problem('continuation_policy_conflict', 409)
    row = db.execute('SELECT evidence FROM continuation_cuts WHERE continuation = ?', (continuation,)).fetchone()
    if row is not None:
        return decode(row['evidence'])
    cutoff = _signed_prefix(db, continuation)
    evidence = {'continuation': continuation, 'proof': proof, 'station': grant['station'],
                'request': 'divide', 'cutoff': cutoff}
    db.execute('INSERT INTO continuation_cuts VALUES (?, ?)', (continuation, encode(evidence)))
    return evidence
