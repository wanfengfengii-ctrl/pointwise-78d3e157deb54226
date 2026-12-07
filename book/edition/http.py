import argparse
import os
from dataclasses import asdict

from book.catalog.copies import init_copy_schema
from book.catalog.freeze import freeze_submission, init_submission_schema, read_submission
from book.catalog.revisions import read_original_revision
from book.catalog.sources import read_source
from book.common import JsonHandler, LocalServer, Problem, identifier, transaction
from book.continuation.service import (configure_policy, continuation_view, divide_continuation,
                                       register_continuation)
from book.edition.preview import build_preview
from book.edition.readback import read_print_handoff
from book.edition.seal import init_seal_schema, is_round_sealed, read_seal_receipt, seal_edition
from book.layout.rounds import create_round, init_layout_schema, revise_columns
from book.merge.intake import init_intake_schema, issue_proof_grant, query_operation, receive_operation
from book.merge.text import init_current_text_schema, read_current_text


def initialize_formal_store(database):
    with transaction(database, write=True) as db:
        init_submission_schema(db)
        init_layout_schema(db)
        init_copy_schema(db)
        init_current_text_schema(db)
        init_intake_schema(db)
        init_seal_schema(db)


class EditionRequestHandler(JsonHandler):
    def route(self, method, path, body):
        if method == 'GET' and path == ('health',):
            return {'status': 'ok'}
        with transaction(self.server.database, write=method in ('POST', 'PATCH')) as db:
            match method, path:
                case 'POST', ('submissions',):
                    return asdict(freeze_submission(db, body))
                case 'GET', ('submissions', submission):
                    return asdict(read_submission(db, submission))
                case 'GET', ('originals', entry, revision):
                    original = read_original_revision(db, entry, revision)
                    if original is None:
                        raise Problem('unknown_revision', 404)
                    source = read_source(db, entry, revision)
                    return {**asdict(original), 'source': source.source}
                case 'POST', ('rounds',):
                    layout = create_round(db, body)
                    return asdict(build_preview(db, layout.round_id))
                case 'PATCH', ('rounds', round_id, 'columns'):
                    if is_round_sealed(db, round_id):
                        raise Problem('round_sealed', 409)
                    revise_columns(db, round_id, body, lambda entry: read_current_text(db, round_id, entry).text)
                    return asdict(build_preview(db, round_id))
                case 'GET', ('previews', round_id):
                    return asdict(build_preview(db, round_id))
                case 'POST', ('previews', round_id):
                    identifier(round_id, 'round')
                    return issue_proof_grant(db, round_id, body, lambda: asdict(build_preview(db, round_id)))
                case 'POST', ('intake',):
                    return receive_operation(db, body, lambda round_id: is_round_sealed(db, round_id))
                case 'GET', ('receipts', op):
                    return query_operation(db, op)
                case 'POST', ('continuations',):
                    return register_continuation(db, body, self.server.policy).as_result()
                case 'GET', ('continuations', continuation, 'grant'):
                    from book.continuation.store import require_grant
                    return require_grant(db, continuation).as_result()
                case 'GET', ('continuations', continuation):
                    return continuation_view(db, continuation)
                case 'POST', ('continuations', continuation, 'cut'):
                    return divide_continuation(db, continuation, body)
                case 'POST', ('seals',):
                    return seal_edition(db, body).result
                case 'GET', ('seals', request):
                    receipt = read_seal_receipt(db, request)
                    if receipt is None:
                        raise Problem('unknown_seal_request', 404)
                    return receipt.result
                case 'GET', ('editions', edition):
                    return asdict(read_print_handoff(db, edition))
                case _:
                    raise Problem('unknown_route', 404)


class LocalServerWithPolicy(LocalServer):
    def __init__(self, handler, database, port, policy, formal_url=None):
        self.policy = policy
        super().__init__(handler, database, port, formal_url)


def serve_edition(database, port=0, policy='formal'):
    policy = configure_policy(policy)
    initialize_formal_store(database)
    return LocalServerWithPolicy(EditionRequestHandler, database, port, policy)


def main():
    parser = argparse.ArgumentParser(description='Formal exhibition handout service')
    parser.add_argument('--db', required=True)
    parser.add_argument('--host', choices=('127.0.0.1',), default='127.0.0.1')
    parser.add_argument('--port', type=int, default=8765)
    parser.add_argument('--policy', choices=('formal', 'proof'),
                        default=os.environ.get('BOOK_CONTINUATION_POLICY', 'formal'))
    args = parser.parse_args()
    with serve_edition(args.db, args.port, args.policy) as server:
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            return


if __name__ == '__main__':
    main()
