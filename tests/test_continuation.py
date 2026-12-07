from tests.helpers import BookTestCase


REGISTRATION = {'continuation': 'C', 'front': 'R', 'back': 'N',
                'proof': 'P', 'entries': ['X', 'Y']}
FIRST = {'kind': 'notice', 'continuation': 'C', 'proof': 'P',
         'op': 'A', 'entry': 'X', 'text': '陶罐'}
SECOND = {**FIRST, 'op': 'B', 'entry': 'Y', 'text': '瓷瓶'}


class ContinuationRuleTests(BookTestCase):
    def prepare_pair(self):
        self.prepare('R', proof=None)
        self.prepare('N', proof=None)
        self.revise(placements=[{'entry': 'N', 'column': 'west'}])
        self.open_proof()

    def register(self, body=REGISTRATION, status=200):
        return self.call('/continuations', 'POST', body, status=status)

    def install(self):
        return self.call('/continuations/C/install', 'POST', {}, local=True)

    def issue(self, body, status=200):
        return self.call('/operations', 'POST', body, local=True, status=status)

    def test_registration_validation_and_references(self):
        self.prepare_pair()
        self.assertEqual(self.call('/continuations/ZZ', status=404)['reason'], 'unknown_continuation')
        self.assertEqual(self.call('/continuations/ZZ/cut', 'POST', {'request': 'divide'},
                                   status=404)['reason'], 'unknown_continuation')
        self.assertEqual(self.call('/continuations/ZZ/install', 'POST', {}, local=True,
                                   status=404)['reason'], 'unknown_continuation')
        self.assertEqual(self.register({**REGISTRATION, 'proof': 'Q'}, status=404)['reason'], 'unknown_proof')
        self.open_proof(round_id='N', proof='PN', station='desk')
        self.assertEqual(self.register({**REGISTRATION, 'proof': 'PN'},
                                       status=409)['reason'], 'proof_conflict')
        self.assertEqual(self.register({**REGISTRATION, 'back': 'R'},
                                       status=409)['reason'], 'continuation_round_conflict')
        self.assertEqual(self.register({**REGISTRATION, 'entries': ['X']},
                                       status=422)['reason'], 'invalid_continuation_entries')
        self.assertEqual(self.register({**REGISTRATION, 'entries': ['X', 'X']},
                                       status=422)['reason'], 'invalid_continuation_entries')
        grant = self.register()
        self.assertIn(grant['policy'], ('formal', 'proof'))
        self.assertEqual(grant['station'], 'desk')
        self.assertEqual(self.register(), grant)
        self.assertEqual(self.register({**REGISTRATION, 'entries': ['Y', 'X']},
                                       status=409)['reason'], 'continuation_conflict')
        self.assertEqual(self.register({**REGISTRATION, 'continuation': 'C2'},
                                       status=409)['reason'], 'continuation_round_conflict')

    def test_controlled_entries_reject_first_ordinary_edit(self):
        self.prepare_pair()
        before = self.operation('edit', 'ordinary-X', 'X', text='陶杯')
        self.assertEqual(self.receive(before)['status'], 'accepted')
        self.register()
        blocked = self.operation('edit', 'late-X', 'X', text='陶盏')
        self.assertEqual(self.receive(blocked, status=409)['reason'], 'continuation_controlled')
        blocked_y = self.operation('edit', 'late-Y', 'Y', text='陶盏')
        self.assertEqual(self.receive(blocked_y, status=409)['reason'], 'continuation_controlled')
        other = self.operation('edit', 'ordinary-N', 'N', text='尾注')
        self.assertEqual(self.receive(other)['status'], 'accepted')
        # an already successful ordinary request still replays by the same parameters
        self.assertEqual(self.receive(before)['status'], 'accepted')

    def test_desk_issue_ordering_and_text_rules(self):
        self.prepare_pair()
        self.register()
        self.install()
        self.assertEqual(self.issue(SECOND, status=409)['reason'], 'notice_out_of_order')
        self.assertEqual(self.issue({**FIRST, 'text': '陶'}, status=422)['reason'],
                         'text_length_mismatch')
        self.assertEqual(self.issue({**FIRST, 'text': '陶\n'}, status=422)['reason'],
                         'text_not_single_line')
        packet = self.issue(FIRST)
        self.assertEqual(packet['kind'], 'notice')
        self.assertEqual(packet['data']['ordinal'], 1)
        self.assertEqual(self.issue({**FIRST, 'text': '青罐'}, status=409)['reason'],
                         'operation_conflict')
        self.assertEqual(self.issue(FIRST), packet)
        self.assertEqual(self.call('/operations/A', local=True), packet)
        second = self.issue(SECOND)
        self.assertEqual(second['data']['ordinal'], 2)
        self.assertEqual(self.issue({**SECOND, 'op': 'B2'}, status=409)['reason'],
                         'continuation_conflict')

    def test_skip_occupies_ordinal_and_keeps_frozen_text(self):
        self.prepare_pair()
        grant = self.register()
        self.install()
        skipped = self.issue({**FIRST, 'text': None})
        self.assertIsNone(skipped['data']['text'])
        receipt = self.receive(skipped)
        self.assertEqual(receipt['status'], 'pending')
        if grant['policy'] == 'proof':
            evidence = self.call('/continuations/C/cut', 'POST', {'request': 'divide'}, local=True)
            self.assertEqual(evidence['cutoff'], 1)
            self.call('/continuations/C/cut', 'POST', {'request': 'divide', 'evidence': evidence})
        else:
            self.call('/continuations/C/cut', 'POST', {'request': 'divide'})
        first = self.call('/continuations/C')
        self.assertEqual(first['cutoff'], 1)
        accepted = self.receipt('A')
        self.assertEqual(accepted['status'], 'accepted')
        self.assertIsNone(accepted['text'])
        self.assertEqual(accepted['batch'], 'R')
        # the frozen text is untouched in the front preview
        self.assertEqual(self.preview('R')['pages'][0]['columns'][0]['entries'][0]['text'], '陶瓶')

    def test_view_lists_missing_and_receipts_without_advancing(self):
        self.prepare_pair()
        self.register()
        self.install()
        packet = self.issue(FIRST)
        before = self.call('/continuations/C')
        self.assertIsNone(before['cutoff'])
        self.assertEqual(before['missing'], {'cut': True, 'items': [1, 2]})
        self.assertEqual(before['receipts'], [])
        # queries never advance intake state
        self.assertEqual(self.call('/continuations/C'), before)
        self.receive(packet)
        waiting = self.call('/continuations/C')
        self.assertEqual(waiting['missing'], {'cut': True, 'items': [2]})
        self.assertEqual(waiting['receipts'], [])
        self.assertEqual(self.call('/receipts/nope', status=404)['reason'], 'unknown_operation')

    def test_notice_replay_conflicts_and_cross_round_reject(self):
        self.prepare_pair()
        self.register()
        self.install()
        packet = self.issue(FIRST)
        self.assertEqual(self.receive({**packet, 'round': 'N'}, status=409)['reason'],
                         'proof_conflict')
        clash = self.operation('edit', 'A', 'X', text='陶杯', status=409)
        self.assertEqual(clash['reason'], 'operation_conflict')
