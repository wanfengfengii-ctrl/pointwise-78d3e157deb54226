from book.catalog.freeze import read_frozen_entry
from book.common import Problem, encode, fields, identifier
from book.continuation.store import (NoticeRecord, accept_notice, list_notices, read_cut_evidence,
                                     read_cut_request, read_cutoff, read_grant, read_notice,
                                     read_notice_for_ordinal, require_grant, save_cut, save_cut_evidence,
                                     save_grant, save_notice)
from book.edition.seal import is_round_sealed
from book.layout.placement import read_position
from book.layout.rounds import read_round
from book.merge.receipts import read_receipt
from book.merge.text import accept_text_edit

NOTICE_KIND = 'notice'
_ENTRY_COUNT = 2


def configure_policy(value):
    if value not in ('formal', 'proof'):
        raise ValueError("continuation policy must be 'formal' or 'proof'")
    return value


def _same_single_line_frozen_text(db, submission, entry):
    original = read_frozen_entry(db, submission, entry)
    if original is None:
        raise Problem('entry_not_in_submission', 422, entry=entry)
    if '\n' in original.text or '\r' in original.text:
        raise Problem('entry_not_single_line', 422, entry=entry)
    return original.text


def register_continuation(db, raw, policy):
    fields(raw, ('continuation', 'front', 'back', 'proof', 'entries'))
    continuation = identifier(raw['continuation'], 'continuation')
    front = identifier(raw['front'], 'front')
    back = identifier(raw['back'], 'back')
    proof = identifier(raw['proof'], 'proof')
    if front == back:
        raise Problem('continuation_round_conflict', 409)
    entries_raw = raw['entries']
    if not isinstance(entries_raw, list) or len(entries_raw) != _ENTRY_COUNT:
        raise Problem('invalid_continuation_entries', 422)
    entries = tuple(identifier(item, 'entry') for item in entries_raw)
    if len(set(entries)) != _ENTRY_COUNT:
        raise Problem('invalid_continuation_entries', 422)

    existing = read_grant(db, continuation)
    if existing is not None:
        if (existing.front, existing.back, existing.proof, existing.entries) != (front, back, proof, entries):
            raise Problem('continuation_conflict', 409)
        return existing

    grant_row = db.execute('SELECT round_id, station, fixed FROM proof_grants WHERE proof = ?', (proof,)).fetchone()
    if grant_row is None:
        raise Problem('unknown_proof', 404)
    if grant_row['round_id'] != front:
        raise Problem('proof_conflict', 409)
    front_round = read_round(db, front)
    back_round = read_round(db, back)
    if is_round_sealed(db, front) or is_round_sealed(db, back):
        raise Problem('round_sealed', 409)
    for round_id in (front, back):
        if db.execute('SELECT 1 FROM continuations WHERE front = ? OR back = ?', (round_id, round_id)).fetchone():
            raise Problem('continuation_round_conflict', 409)

    texts = {}
    for entry in entries:
        for round_id, submission in ((front, front_round.submission), (back, back_round.submission)):
            if read_position(db, round_id, entry) is None:
                raise Problem('entry_not_in_round', 422, entry=entry, round=round_id)
        front_text = _same_single_line_frozen_text(db, front_round.submission, entry)
        back_text = _same_single_line_frozen_text(db, back_round.submission, entry)
        if front_text != back_text:
            raise Problem('continuation_text_conflict', 409, entry=entry)
        texts[entry] = front_text

    from book.continuation.store import ContinuationGrant
    grant = ContinuationGrant(continuation, front, back, proof, grant_row['station'], policy,
                              entries, texts)
    save_grant(db, grant)
    return grant


def _parse_notice_packet(packet):
    fields(packet, ('version', 'round', 'proof', 'station', 'op', 'kind', 'data'))
    if type(packet['version']) is not int or packet['version'] != 1:
        raise Problem('unsupported_packet_version')
    if packet['kind'] != NOTICE_KIND:
        raise Problem('unknown_operation_kind')
    round_id = identifier(packet['round'], 'round')
    proof = identifier(packet['proof'], 'proof')
    station = identifier(packet['station'], 'station')
    op = identifier(packet['op'], 'op')
    data = fields(packet['data'], ('continuation', 'ordinal', 'entry', 'text'))
    continuation = identifier(data['continuation'], 'continuation')
    entry = identifier(data['entry'], 'entry')
    if type(data['ordinal']) is not int or not 1 <= data['ordinal'] <= _ENTRY_COUNT:
        raise Problem('invalid_ordinal', 422)
    ordinal = data['ordinal']
    text = data['text']
    if text is not None:
        if not isinstance(text, str) or not text:
            raise Problem('invalid_text', 422, field='text')
        if '\n' in text or '\r' in text:
            raise Problem('text_not_single_line', 422)
    return round_id, proof, station, op, continuation, ordinal, entry, text


def _pending_result(packet, continuation, ordinal, entry):
    return {'round': packet['round'], 'proof': packet['proof'], 'op': packet['op'], 'kind': NOTICE_KIND,
            'status': 'pending', 'continuation': continuation, 'ordinal': ordinal, 'entry': entry,
            'text': packet['data']['text']}


def _accepted_result(packet, continuation, ordinal, entry, batch, text):
    return {'round': packet['round'], 'proof': packet['proof'], 'op': packet['op'], 'kind': NOTICE_KIND,
            'status': 'accepted', 'continuation': continuation, 'ordinal': ordinal, 'entry': entry,
            'batch': batch, 'text': text}


def _advance(db, grant):
    """Assign every already-received continuous prefix once a cutoff is fixed."""
    cutoff = read_cutoff(db, grant.continuation)
    if cutoff is None:
        return
    for ordinal in range(1, _ENTRY_COUNT + 1):
        record = read_notice_for_ordinal(db, grant.continuation, ordinal)
        if record is None or record.status == 'accepted':
            if record is None:
                break
            continue
        batch = grant.front if ordinal <= cutoff else grant.back
        if is_round_sealed(db, batch):
            raise Problem('round_sealed', 409)
        if record.text is not None:
            accept_text_edit(db, batch, record.entry, record.text)
        result = _accepted_result(record.packet, grant.continuation, ordinal, record.entry, batch, record.text)
        accept_notice(db, record, batch, result)


def receive_notice(db, packet):
    round_id, proof, station, op, continuation, ordinal, entry, text = _parse_notice_packet(packet)
    prior = read_notice(db, op)
    if prior is not None:
        if encode(prior.packet) != encode(packet):
            raise Problem('operation_conflict', 409)
        return prior.result
    if read_receipt(db, op) is not None:
        raise Problem('operation_conflict', 409)

    grant = require_grant(db, continuation)
    if grant.proof != proof:
        raise Problem('proof_conflict', 409)
    grant_row = db.execute('SELECT round_id, station FROM proof_grants WHERE proof = ?', (proof,)).fetchone()
    if grant_row['round_id'] != round_id or grant_row['station'] != station:
        raise Problem('proof_conflict', 409)
    if round_id != grant.front:
        raise Problem('continuation_conflict', 409)
    if ordinal > len(grant.entries) or grant.entries[ordinal - 1] != entry:
        raise Problem('continuation_conflict', 409)
    occupying = read_notice_for_ordinal(db, continuation, ordinal)
    if occupying is not None:
        raise Problem('continuation_conflict', 409)
    expected_text = grant.texts[entry]
    if text is not None and len(text) != len(expected_text):
        raise Problem('text_length_mismatch', 422, entry=entry)

    pending = _pending_result(packet, continuation, ordinal, entry)
    record = NoticeRecord(op, round_id, proof, continuation, ordinal, entry, text, packet, 'pending', pending)
    save_notice(db, record, pending)
    _advance(db, grant)
    return read_notice(db, op).result


def _formal_cutoff(db, continuation):
    cutoff = 0
    for ordinal in range(1, _ENTRY_COUNT + 1):
        if read_notice_for_ordinal(db, continuation, ordinal) is None:
            break
        cutoff = ordinal
    return cutoff


def _read_evidence(raw):
    evidence = raw.get('evidence')
    if evidence is None:
        return None
    if not isinstance(evidence, dict):
        raise Problem('invalid_evidence', 422)
    fields(evidence, ('continuation', 'proof', 'station', 'request', 'cutoff'))
    if type(evidence['cutoff']) is not int or not 0 <= evidence['cutoff'] <= _ENTRY_COUNT:
        raise Problem('invalid_evidence', 422)
    return evidence


def divide_continuation(db, continuation, raw):
    fields(raw, ('request',), ('evidence',))
    if raw['request'] != 'divide':
        raise Problem('invalid_cut_request', 422)
    grant = require_grant(db, continuation)
    stored_request = read_cut_request(db, continuation)
    evidence = _read_evidence(raw)
    current_cutoff = read_cutoff(db, continuation)

    if grant.policy == 'formal':
        if evidence is not None:
            raise Problem('continuation_policy_conflict', 409)
        if stored_request is not None:
            if encode(stored_request) != encode(raw):
                raise Problem('continuation_conflict', 409)
            return {'continuation': continuation, 'proof': grant.proof, 'station': grant.station,
                    'request': 'divide', 'status': 'cut', 'cutoff': current_cutoff}
        cutoff = _formal_cutoff(db, continuation)
        save_cut(db, continuation, cutoff, raw)
        _advance(db, grant)
        return {'continuation': continuation, 'proof': grant.proof, 'station': grant.station,
                'request': 'divide', 'status': 'cut', 'cutoff': cutoff}

    if evidence is None:
        if stored_request is not None and encode(stored_request) != encode(raw):
            raise Problem('continuation_conflict', 409)
        result = {'continuation': continuation, 'proof': grant.proof, 'station': grant.station,
                  'request': 'divide', 'status': 'pending'}
        if current_cutoff is not None:
            result['cutoff'] = current_cutoff
        return result
    if (evidence['continuation'] != continuation or evidence['proof'] != grant.proof
            or evidence['station'] != grant.station or evidence['request'] != 'divide'):
        raise Problem('invalid_evidence', 409)
    winning_evidence = read_cut_evidence(db, continuation)
    if winning_evidence is not None:
        if encode(winning_evidence) != encode(evidence):
            raise Problem('continuation_conflict', 409)
        return {'continuation': continuation, 'proof': grant.proof, 'station': grant.station,
                'request': 'divide', 'status': 'cut', 'cutoff': current_cutoff}
    cutoff = evidence['cutoff']
    save_cut(db, continuation, cutoff, raw)
    save_cut_evidence(db, continuation, evidence)
    _advance(db, grant)
    return {'continuation': continuation, 'proof': grant.proof, 'station': grant.station,
            'request': 'divide', 'status': 'cut', 'cutoff': cutoff}


def continuation_view(db, continuation):
    grant = require_grant(db, continuation)
    cutoff = read_cutoff(db, continuation)
    notices = list_notices(db, continuation)
    missing_items = [ordinal for ordinal in range(1, _ENTRY_COUNT + 1)
                     if read_notice_for_ordinal(db, continuation, ordinal) is None]
    receipts = [record.result for record in notices if record.status == 'accepted']
    return {'grant': grant.as_result(), 'cutoff': cutoff,
            'missing': {'cut': cutoff is None, 'items': missing_items}, 'receipts': receipts}


def continuation_blockers(db, round_id):
    from book.continuation.store import round_continuations
    blockers = []
    for continuation in round_continuations(db, round_id):
        grant = read_grant(db, continuation)
        cutoff = read_cutoff(db, continuation)
        if round_id == grant.front:
            if cutoff is None:
                blockers.append(f'{continuation}:cut')
                continue
            for ordinal in range(1, cutoff + 1):
                record = read_notice_for_ordinal(db, continuation, ordinal)
                if record is None or record.status != 'accepted':
                    blockers.append(f'{continuation}:{record.op if record else ordinal}')
        else:
            if not is_round_sealed(db, grant.front):
                blockers.append(f'{continuation}:front')
            for ordinal in range(1, _ENTRY_COUNT + 1):
                record = read_notice_for_ordinal(db, continuation, ordinal)
                if record is None or record.status != 'accepted':
                    blockers.append(f'{continuation}:{record.op if record else ordinal}')
    return blockers


def continuation_block(db, round_id):
    from book.continuation.store import round_continuations
    continuations = round_continuations(db, round_id)
    if not continuations:
        return None
    continuation = continuations[0]
    grant = read_grant(db, continuation)
    cutoff = read_cutoff(db, continuation)
    notices = []
    for record in list_notices(db, continuation):
        if record.status != 'accepted' or record.text is None or record.result['batch'] != round_id:
            continue
        from book.catalog.freeze import read_frozen_entry
        submission = read_round(db, round_id).submission
        frozen = read_frozen_entry(db, submission, record.entry)
        notices.append({'ordinal': record.ordinal, 'entry': record.entry, 'op': record.op,
                        'text': record.text, 'revision': frozen.revision, 'source': frozen.source})
    notices.sort(key=lambda item: item['ordinal'])
    return {'id': continuation, 'notices': notices}
