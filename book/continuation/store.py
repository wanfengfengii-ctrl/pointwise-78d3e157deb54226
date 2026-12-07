from dataclasses import dataclass

from book.common import Problem, decode, encode


@dataclass(frozen=True)
class ContinuationGrant:
    continuation: str
    front: str
    back: str
    proof: str
    station: str
    policy: str
    entries: tuple
    texts: dict

    def as_result(self):
        return {'continuation': self.continuation, 'front': self.front, 'back': self.back,
                'proof': self.proof, 'entries': list(self.entries), 'station': self.station,
                'policy': self.policy}


@dataclass(frozen=True)
class NoticeRecord:
    op: str
    round_id: str
    proof: str
    continuation: str
    ordinal: int
    entry: str
    text: str | None
    packet: dict
    status: str
    result: dict


def init_continuation_schema(db):
    db.execute('''CREATE TABLE IF NOT EXISTS continuations (
        continuation TEXT PRIMARY KEY,
        front TEXT NOT NULL REFERENCES layout_rounds(round_id),
        back TEXT NOT NULL REFERENCES layout_rounds(round_id),
        proof TEXT NOT NULL REFERENCES proof_grants(proof),
        station TEXT NOT NULL,
        policy TEXT NOT NULL CHECK (policy IN ('formal', 'proof')),
        entries TEXT NOT NULL,
        texts TEXT NOT NULL,
        cutoff INTEGER CHECK (cutoff BETWEEN 0 AND 2),
        cut_request TEXT,
        cut_evidence TEXT
    )''')
    db.execute('''CREATE TABLE IF NOT EXISTS continuation_receipts (
        op TEXT PRIMARY KEY,
        round_id TEXT NOT NULL,
        proof TEXT NOT NULL,
        continuation TEXT NOT NULL REFERENCES continuations(continuation),
        ordinal INTEGER NOT NULL,
        entry TEXT NOT NULL,
        notice_text TEXT,
        packet TEXT NOT NULL,
        status TEXT NOT NULL CHECK (status IN ('pending', 'accepted')),
        result TEXT NOT NULL,
        UNIQUE (continuation, ordinal)
    )''')
    db.execute('CREATE INDEX IF NOT EXISTS continuation_round ON continuation_receipts (round_id, ordinal)')


def read_grant(db, continuation):
    row = db.execute('SELECT * FROM continuations WHERE continuation = ?', (continuation,)).fetchone()
    if row is None:
        return None
    return ContinuationGrant(row['continuation'], row['front'], row['back'], row['proof'],
                             row['station'], row['policy'], tuple(decode(row['entries'])),
                             decode(row['texts']))


def read_cutoff(db, continuation):
    row = db.execute('SELECT cutoff FROM continuations WHERE continuation = ?', (continuation,)).fetchone()
    return row['cutoff'] if row is not None else None


def save_grant(db, grant):
    db.execute('''INSERT INTO continuations (continuation, front, back, proof, station, policy,
                                              entries, texts) VALUES (?, ?, ?, ?, ?, ?, ?, ?)''',
               (grant.continuation, grant.front, grant.back, grant.proof, grant.station,
                grant.policy, encode(list(grant.entries)), encode(grant.texts)))


def save_cut(db, continuation, cutoff, request):
    db.execute('''UPDATE continuations SET cutoff = ?, cut_request = ? WHERE continuation = ?''',
               (cutoff, encode(request), continuation))


def read_cut_request(db, continuation):
    row = db.execute('SELECT cut_request FROM continuations WHERE continuation = ?', (continuation,)).fetchone()
    return decode(row['cut_request']) if row is not None and row['cut_request'] is not None else None


def read_cut_evidence(db, continuation):
    row = db.execute('SELECT cut_evidence FROM continuations WHERE continuation = ?', (continuation,)).fetchone()
    return decode(row['cut_evidence']) if row is not None and row['cut_evidence'] is not None else None


def save_cut_evidence(db, continuation, evidence):
    db.execute('UPDATE continuations SET cut_evidence = ? WHERE continuation = ?',
               (encode(evidence), continuation))


def read_notice(db, op):
    row = db.execute('SELECT * FROM continuation_receipts WHERE op = ?', (op,)).fetchone()
    if row is None:
        return None
    return NoticeRecord(row['op'], row['round_id'], row['proof'], row['continuation'], row['ordinal'],
                        row['entry'], row['notice_text'], decode(row['packet']), row['status'],
                        decode(row['result']))


def read_notice_for_ordinal(db, continuation, ordinal):
    row = db.execute('SELECT * FROM continuation_receipts WHERE continuation = ? AND ordinal = ?',
                     (continuation, ordinal)).fetchone()
    if row is None:
        return None
    return NoticeRecord(row['op'], row['round_id'], row['proof'], row['continuation'], row['ordinal'],
                        row['entry'], row['notice_text'], decode(row['packet']), row['status'],
                        decode(row['result']))


def list_notices(db, continuation):
    rows = db.execute('SELECT * FROM continuation_receipts WHERE continuation = ? ORDER BY ordinal',
                      (continuation,))
    return [NoticeRecord(row['op'], row['round_id'], row['proof'], row['continuation'], row['ordinal'],
                         row['entry'], row['notice_text'], decode(row['packet']), row['status'],
                         decode(row['result'])) for row in rows]


def list_notices_for_round(db, round_id):
    rows = db.execute('SELECT * FROM continuation_receipts WHERE round_id = ? ORDER BY ordinal', (round_id,))
    return [NoticeRecord(row['op'], row['round_id'], row['proof'], row['continuation'], row['ordinal'],
                         row['entry'], row['notice_text'], decode(row['packet']), row['status'],
                         decode(row['result'])) for row in rows]


def save_notice(db, record, result):
    db.execute('''INSERT INTO continuation_receipts (op, round_id, proof, continuation, ordinal, entry,
                                                     notice_text, packet, status, result)
                  VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                  ON CONFLICT(op) DO NOTHING''',
               (record.op, record.round_id, record.proof, record.continuation, record.ordinal,
                record.entry, record.text, encode(record.packet), record.status, encode(result)))


def accept_notice(db, record, batch, result):
    db.execute('''UPDATE continuation_receipts SET status = 'accepted', result = ? WHERE op = ?''',
               (encode(result), record.op))


def round_continuations(db, round_id):
    rows = db.execute('SELECT continuation FROM continuations WHERE front = ? OR back = ?',
                      (round_id, round_id)).fetchall()
    return [row['continuation'] for row in rows]


def entry_is_controlled(db, round_id, entry):
    for continuation in round_continuations(db, round_id):
        grant = read_grant(db, continuation)
        if entry in grant.entries:
            return True
    return False


def require_grant(db, continuation):
    grant = read_grant(db, continuation)
    if grant is None:
        raise Problem('unknown_continuation', 404, continuation=continuation)
    return grant
