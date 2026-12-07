import argparse
import json
import unittest

from tests.helpers import BookTestCase, labels


REGISTRATION = {'continuation': 'C', 'front': 'R', 'back': 'N',
                'proof': 'P', 'entries': ['X', 'Y']}
FIRST = {'kind': 'notice', 'continuation': 'C', 'proof': 'P',
         'op': 'A', 'entry': 'X', 'text': '陶罐'}
SECOND = {**FIRST, 'op': 'B', 'entry': 'Y', 'text': '瓷瓶'}
ORIGINAL = {'X': '陶瓶', 'Y': '陶瓶'}


class TwoBatches(BookTestCase):
    def prepare_pair(self):
        self.prepare('R', proof=None)
        self.prepare('N', proof=None)
        self.revise(placements=[{'entry': 'N', 'column': 'west'}])
        self.open_proof()

    def texts(self, preview):
        return {entry: text for _, entry, text in labels(preview) if entry in ORIGINAL}

    def show(self, **observed):
        print(json.dumps(observed, ensure_ascii=False, sort_keys=True))


class Baseline(TwoBatches):
    def test_old_packets_stay_bound_to_the_first_batch(self):
        self.assertEqual(self.call('/health'), {'status': 'ok'})
        self.prepare_pair()
        a = self.operation('edit', 'A', 'X', text='陶罐')
        b = self.operation('edit', 'B', 'Y', text='瓷瓶')
        received = self.receive(b)
        self.assertEqual(received['status'], 'accepted')
        self.assertEqual(self.seal()['status'], 'sealed')
        front = self.texts(self.call('/editions/print-R')['preview'])
        back = self.texts(self.preview('N'))
        late = self.receive(a, status=409)
        relabelled = self.receive({**a, 'round': 'N'}, status=409)
        self.assertEqual(front, {**ORIGINAL, 'Y': '瓷瓶'})
        self.assertEqual(back, ORIGINAL)
        self.assertEqual(late['reason'], 'round_sealed')
        self.assertEqual(relabelled['reason'], 'proof_conflict')
        self.show(first_delivery=received['op'], front=front, back=back,
                  late=late['reason'], relabelled=relabelled['reason'])


class Continuation(TwoBatches):
    def register(self):
        grant = self.call('/continuations', 'POST', REGISTRATION)
        self.assertIn(grant['policy'], ('formal', 'proof'))
        self.assertEqual(self.call('/continuations/C/install', 'POST', {}, local=True), grant)
        return grant

    def issue(self, request, status=200):
        return self.call('/operations', 'POST', request, local=True, status=status)

    def cut(self, *, local=False, evidence=None):
        request = {'request': 'divide'}
        if evidence is not None:
            request['evidence'] = evidence
        return self.call('/continuations/C/cut', 'POST', request, local=local)

    def check_print(self, round_id, expected_texts, requests):
        handoff = self.call(f'/editions/print-{round_id}')
        self.assertEqual(self.texts(handoff['preview']), expected_texts)
        continuation = handoff['preview']['continuation']
        self.assertEqual(continuation['id'], 'C')
        notices = continuation['notices']
        self.assertEqual([notice['op'] for notice in notices], [r['op'] for r in requests])
        source_by_entry = {entry['entry']: entry for entry in self.sample['submission']['entries']}
        for notice, request in zip(notices, requests):
            entry = request['entry']
            source = source_by_entry[entry]
            self.assertEqual(notice['entry'], entry)
            self.assertEqual(notice['ordinal'], REGISTRATION['entries'].index(entry) + 1)
            self.assertEqual(notice['text'], request['text'])
            self.assertEqual(notice['revision'], source['revision'])
            self.assertEqual(notice['source'], source['source'])
        return handoff

    def check_receipts(self, first, second, first_batch, second_batch):
        expected = [(first, first_batch), (second, second_batch)]
        receipts = self.call('/continuations/C')['receipts']
        self.assertEqual(len(receipts), len(expected))
        for ordinal, (receipt, (request, batch)) in enumerate(zip(receipts, expected), 1):
            required = {'status': 'accepted', 'continuation': 'C', 'ordinal': ordinal,
                        'entry': request['entry'], 'op': request['op'], 'batch': batch,
                        'text': request['text']}
            self.assertEqual({field: receipt[field] for field in required}, required)
            self.assertEqual(self.receipt(request['op']), receipt)
        return receipts

    def test_second_arrives_first_and_cut_survives_a_discarded_reply(self):
        self.prepare_pair()
        old_edit = self.operation('edit', 'ordinary-X', 'X', text='陶杯')
        grant = self.register()
        self.receive(old_edit, status=409)
        ordinary = self.operation('edit', 'ordinary-N', 'N', text='尾注')
        self.assertEqual(self.receive(ordinary)['status'], 'accepted')
        self.stop_formal()
        self.issue(FIRST)
        self.restart_proof()
        a = self.issue(FIRST)
        self.assertEqual(a, self.call('/operations/A', local=True))
        self.issue({**FIRST, 'text': '青罐'}, status=409)
        b = self.issue(SECOND)
        evidence = None
        if grant['policy'] == 'proof':
            self.cut(local=True)
            self.restart_proof()
            evidence = self.cut(local=True)
            self.assertEqual(evidence['cutoff'], 2)
        self.stop_proof()
        self.start_formal()

        self.assertEqual(self.receive(b)['status'], 'pending')
        inspected = self.call('/continuations/C')
        self.assertIsNone(inspected['cutoff'])
        self.assertEqual(inspected['missing'], {'cut': True, 'items': [1]})
        self.assertEqual(self.call('/continuations/C'), inspected)
        self.assertEqual(self.seal('back-press', 'N')['status'], 'pending')
        if evidence is None:
            self.cut()
            self.restart_formal()
            cutoff = self.cut()
            self.assertEqual(cutoff['cutoff'], 0)
            self.assertEqual(self.seal()['status'], 'sealed')
            front = self.check_print('R', ORIGINAL, [])
            self.receive(a)
            self.receive(b)
            self.assertEqual(self.seal('back-press', 'N')['status'], 'sealed')
            back = self.check_print('N', {'X': '陶罐', 'Y': '瓷瓶'}, [FIRST, SECOND])
            batches = ('N', 'N')
        else:
            self.assertEqual(self.cut()['status'], 'pending')
            self.assertEqual(self.seal()['status'], 'pending')
            self.call('/editions/print-R', status=404)
            self.cut(evidence=evidence)
            self.restart_formal()
            cutoff = self.cut(evidence=evidence)
            self.assertEqual(cutoff['cutoff'], 2)
            self.assertEqual(self.seal()['status'], 'pending')
            self.receive(a)
            self.receive(b)
            self.assertEqual(self.seal()['status'], 'sealed')
            front = self.check_print('R', {'X': '陶罐', 'Y': '瓷瓶'}, [FIRST, SECOND])
            self.assertEqual(self.seal('back-press', 'N')['status'], 'sealed')
            back = self.check_print('N', ORIGINAL, [])
            batches = ('R', 'R')
        self.restart_formal()
        receipts = self.check_receipts(FIRST, SECOND, *batches)
        self.assertEqual(self.receive(a), receipts[0])
        self.assertEqual(self.receive(b), receipts[1])
        self.receive({**b, 'round': 'N'}, status=409)
        self.assertEqual(self.call('/continuations/C')['cutoff'], cutoff['cutoff'])
        self.assertEqual(self.call('/editions/print-R'), front)
        self.assertEqual(self.call('/editions/print-N'), back)
        self.show(policy=grant['policy'], cutoff=cutoff['cutoff'], receipts=receipts,
                  front=front['preview']['continuation'], back=back['preview']['continuation'])

    def split_at_one(self, first):
        self.prepare('legacy', proof=None)
        old_id = self.seal('legacy-press', 'legacy')['edition']
        old_edition = self.call(f'/editions/{old_id}')
        self.prepare_pair()
        grant = self.register()
        self.issue(SECOND, status=409)
        a = self.issue(first)
        self.receive(a)
        evidence = self.cut(local=True) if grant['policy'] == 'proof' else None
        cutoff = self.cut(evidence=evidence)
        self.assertEqual(cutoff['cutoff'], 1)
        b = self.issue(SECOND)
        self.receive(b)
        self.assertEqual(self.seal('back-press', 'N')['status'], 'pending')
        self.assertEqual(self.seal()['status'], 'sealed')
        front_texts = ORIGINAL if first['text'] is None else {**ORIGINAL, 'X': first['text']}
        front_requests = [] if first['text'] is None else [first]
        front = self.check_print('R', front_texts, front_requests)
        self.assertEqual(self.seal('back-press', 'N')['status'], 'sealed')
        back = self.check_print('N', {**ORIGINAL, 'Y': '瓷瓶'}, [SECOND])
        self.restart_formal()
        self.assertEqual(self.call('/editions/print-R'), front)
        self.assertEqual(self.call(f'/editions/{old_id}'), old_edition)
        self.assertEqual(self.call('/continuations', 'POST', REGISTRATION), grant)
        self.call('/continuations', 'POST', {**REGISTRATION, 'entries': ['Y', 'X']}, status=409)
        receipts = self.check_receipts(first, SECOND, 'R', 'N')
        self.show(policy=grant['policy'], cutoff=cutoff['cutoff'], receipts=receipts,
                  front=front['preview']['continuation'], back=back['preview']['continuation'])

    def test_one_notice_in_each_batch(self):
        self.split_at_one(FIRST)

    def test_skip_uses_a_position_but_leaves_the_text(self):
        self.split_at_one({**FIRST, 'text': None})


def main():
    parser = argparse.ArgumentParser(description='Exercise the two print batches over HTTP')
    parser.add_argument('mode', choices=('v1', 'v2'))
    args = parser.parse_args()
    test_case = Baseline if args.mode == 'v1' else Continuation
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(test_case)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    return 0 if result.wasSuccessful() else 1


if __name__ == '__main__':
    raise SystemExit(main())
