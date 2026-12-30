"""
Tests for the upload, status, batch and question routes.

They run the real Flask app and pipeline with a stand-in chat model and stand-in
embeddings, so no API key, model download or network is needed. The app uses paths
relative to backend/, so it runs from a temporary directory instead of the repo.
"""

import io
import os
import sys
import tempfile
import time
import unittest
from datetime import timedelta
from types import SimpleNamespace
from unittest import mock

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
for folder in ('', 'rag', 'backend'):
    sys.path.insert(0, os.path.join(ROOT, folder))

_original_cwd = os.getcwd()
_workdir = tempfile.TemporaryDirectory()
os.makedirs(os.path.join(_workdir.name, 'backend'))
os.chdir(os.path.join(_workdir.name, 'backend'))
try:
    with mock.patch.dict(os.environ, {'GROQ_API_KEY': 'gsk_' + 'x' * 40, 'FLASK_ENV': 'development'}):
        import rag_pipeline
        import server
        from embedding import FakeEmbeddings
    IMPORTS_AVAILABLE = True
except ImportError as e:
    IMPORTS_AVAILABLE = False
    IMPORT_ERROR = str(e)
finally:
    os.chdir(_original_cwd)


def setUpModule():
    os.chdir(os.path.join(_workdir.name, 'backend'))


def tearDownModule():
    os.chdir(_original_cwd)
    _workdir.cleanup()


class EchoChatModel:
    """Answers with the prompt it was given, which contains the retrieved text."""

    def __init__(self, *args, **kwargs):
        pass

    def initialize_chat_model(self):
        return SimpleNamespace(invoke=lambda messages: SimpleNamespace(content=str(messages)))


@unittest.skipUnless(IMPORTS_AVAILABLE, "server dependencies not installed")
class UploadFlowTestCase(unittest.TestCase):

    def setUp(self):
        for patcher in (
            mock.patch.object(rag_pipeline, 'ChatModel', EchoChatModel),
            mock.patch.object(rag_pipeline.EmbeddingsCreator, 'create_embeddings', lambda self: FakeEmbeddings()),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        server.rate_limiter.requests.clear()
        self.client = server.app.test_client()

    def upload(self, name, content):
        response = self.client.post('/upload_file', data={'file': (io.BytesIO(content), name)})
        self.assertEqual(response.status_code, 201, response.get_json())

    def upload_batch(self, *files):
        return self.client.post('/upload_batch', data={
            'files': [(io.BytesIO(content), name) for name, content in files]
        })

    def final_status(self):
        for _ in range(50):
            status = self.client.get('/status').get_json()
            if status['status'] != 'processing':
                break
            time.sleep(0.1)
        return status

    def ask(self, question, **fields):
        return self.client.post('/ask_ai', json={'prompt': question, **fields})

    def analytics(self):
        response = self.client.get('/analytics_data')
        self.assertEqual(response.status_code, 200)
        return response.get_json()['analytics']


class TestSingleUpload(UploadFlowTestCase):

    def test_answers_from_the_uploaded_document(self):
        self.upload('lease.txt', b'The monthly rent is 4200 dollars.')
        self.assertEqual(self.final_status()['status'], 'ready')
        self.assertIn('4200 dollars', self.ask('How much is the rent?').get_json()['result'])

    def test_chat_history_reaches_the_model(self):
        self.upload('lease.txt', b'The monthly rent is 4200 dollars.')
        self.assertEqual(self.final_status()['status'], 'ready')
        answer = self.ask('And the deposit?', chat_history=[
            {'type': 'human', 'content': 'earlier question'},
            {'type': 'ai', 'content': 'earlier answer'},
        ]).get_json()['result']
        self.assertIn("{'role': 'user', 'content': 'earlier question'}", answer)
        self.assertIn("{'role': 'assistant', 'content': 'earlier answer'}", answer)


class TestVisitorsAreSeparate(UploadFlowTestCase):

    def test_visitor_without_a_session_cannot_ask(self):
        self.upload('lease.txt', b'The monthly rent is 4200 dollars.')
        self.assertEqual(self.final_status()['status'], 'ready')

        self.client = server.app.test_client()
        answer = self.ask('How much is the rent?')
        self.assertEqual(answer.status_code, 400)
        self.assertEqual(answer.get_json(), {
            'error': 'No active session. Please upload a document first.',
            'status': 'no_session',
        })

    def test_same_file_name_keeps_each_visitors_content(self):
        first, second = server.app.test_client(), server.app.test_client()
        with server.session_manager.lock:  # keeps background processing waiting for both uploads
            self.client = first
            self.upload('lease.txt', b'The monthly rent is 4200 dollars.')
            self.client = second
            self.upload('lease.txt', b'The monthly rent is 9900 dollars.')

        for client, own, other in ((first, '4200', '9900'), (second, '9900', '4200')):
            self.client = client
            status = self.final_status()
            self.assertEqual((status['status'], status['session_info']['file_name']), ('ready', 'lease.txt'))
            answer = self.ask('How much is the rent?').get_json()['result']
            self.assertIn(own, answer)
            self.assertNotIn(other, answer)

    def test_analytics_lists_only_own_documents(self):
        self.upload('first.txt', b'The monthly rent is 4200 dollars.')
        self.client = server.app.test_client()
        self.upload('second.txt', b'The notice period is 45 days.')
        self.assertEqual(self.final_status()['status'], 'ready')

        analytics = self.analytics()
        self.assertEqual([doc['fileName'] for doc in analytics['recent_documents']], ['second.txt'])
        self.assertEqual((analytics['total_documents'], analytics['processed_documents']), (1, 1))

    def test_analytics_is_empty_without_a_session(self):
        self.upload('lease.txt', b'The monthly rent is 4200 dollars.')
        self.client = server.app.test_client()
        self.assertEqual(self.analytics(), {
            'total_documents': 0,
            'processed_documents': 0,
            'processing_documents': 0,
            'failed_documents': 0,
            'documents_by_type': {},
            'recent_documents': [],
        })

    def test_session_id_does_not_depend_on_the_file(self):
        path = os.path.join(tempfile.mkdtemp(dir=server.upload_dir), 'lease.txt')
        ids = {server.session_manager.create_session(path) for _ in range(2)}
        self.assertEqual(len(ids), 2)

    def test_analytics_is_empty_after_the_session_expires(self):
        self.upload('lease.txt', b'The monthly rent is 4200 dollars.')
        self.assertEqual(self.final_status()['status'], 'ready')
        with mock.patch.object(server.session_manager, 'session_timeout', timedelta(0)):
            self.assertEqual(self.analytics()['total_documents'], 0)

    def test_shortened_session_id_gives_no_access(self):
        self.upload('lease.txt', b'The monthly rent is 4200 dollars.')
        self.assertEqual(self.final_status()['status'], 'ready')
        with self.client.session_transaction() as cookie:
            session_id = cookie['rag_session_id']

        self.client = server.app.test_client()
        for sent, total in ((session_id, 1), (session_id[:8] + '...', 0), (session_id[:8], 0)):
            with self.subTest(length=len(sent)):
                response = self.client.get('/analytics_data', headers={'X-Session-ID': sent})
                self.assertEqual(response.get_json()['analytics']['total_documents'], total)

    def test_session_list_has_no_file_names(self):
        self.upload('private.txt', b'The monthly rent is 4200 dollars.')
        self.client = server.app.test_client()
        self.assertNotIn('private.txt', self.client.get('/session/list').get_data(as_text=True))


class TestUploadsAreDeletedWithTheSession(UploadFlowTestCase):

    def end_sessions(self):
        with mock.patch.object(server.session_manager, 'session_timeout', timedelta(0)):
            server.session_manager.cleanup_all_sessions()

    def setUp(self):
        super().setUp()
        self.end_sessions()
        self.before = os.listdir(server.upload_dir)

    def test_single_upload(self):
        self.upload('lease.txt', b'The monthly rent is 4200 dollars.')
        self.assertEqual(self.final_status()['status'], 'ready')
        self.assertEqual(len(os.listdir(server.upload_dir)), len(self.before) + 1)
        self.end_sessions()
        self.assertCountEqual(os.listdir(server.upload_dir), self.before)

    def test_batch_deletes_unreadable_files_at_once_and_the_rest_later(self):
        self.upload_batch(
            ('blank.txt', b'  '),
            ('rent.txt', b'The monthly rent is 4200 dollars.'),
            ('notice.txt', b'The notice period is 45 days.'),
        )
        self.assertEqual(len(os.listdir(server.upload_dir)), len(self.before) + 2)
        self.end_sessions()
        self.assertCountEqual(os.listdir(server.upload_dir), self.before)

    def test_other_files_in_the_folder_are_kept(self):
        with tempfile.TemporaryDirectory() as folder:
            for name in ('lease.txt', 'other.txt'):
                open(os.path.join(folder, name), 'w').close()
            server.session_manager.create_session(os.path.join(folder, 'lease.txt'))
            self.end_sessions()
            self.assertEqual(os.listdir(folder), ['other.txt'])


class TestRemovedAnalysis(UploadFlowTestCase):

    def test_document_analysis_route_is_gone(self):
        self.upload('lease.txt', b'The monthly rent is 4200 dollars.')
        self.assertEqual(self.final_status()['status'], 'ready')
        self.assertEqual(self.client.get('/document_analysis').status_code, 404)


class TestFailedProcessing(UploadFlowTestCase):

    def assert_failed(self, expected):
        status = self.final_status()
        self.assertEqual(status['status'], 'failed')
        self.assertIn(expected, status['message'])

        answer = self.ask('How much is the rent?')
        self.assertEqual(answer.status_code, 400)
        self.assertEqual(answer.get_json()['status'], 'failed')
        self.assertEqual(answer.get_json()['error'], status['message'])

    def test_document_with_only_blank_text(self):
        self.upload('blank.txt', b'  \n\n ')
        self.assert_failed('No text could be read')

    def test_analytics_reports_the_document_as_failed(self):
        self.upload('blank.txt', b'  \n\n ')
        self.assertEqual(self.final_status()['status'], 'failed')
        analytics = self.analytics()
        self.assertEqual((analytics['failed_documents'], analytics['processing_documents']), (1, 0))
        self.assertEqual(analytics['recent_documents'][0]['status'], 'failed')

    def test_document_the_loader_cannot_read(self):
        with mock.patch.object(rag_pipeline.LoadDocuments, 'load_document', lambda self: []):
            self.upload('scan.txt', b'unreadable scan')
            self.assert_failed('No text could be read')

    def test_chat_model_setup_error_hides_internals(self):
        with mock.patch.object(EchoChatModel, 'initialize_chat_model', side_effect=RuntimeError('secret detail')):
            self.upload('model.txt', b'The monthly rent is 4200 dollars.')
            self.assert_failed('could not be prepared')
        self.assertNotIn('secret detail', self.final_status()['message'])


class TestBatchUpload(UploadFlowTestCase):

    def test_answers_from_every_file_with_the_same_cookie(self):
        response = self.upload_batch(
            ('rent.txt', b'The monthly rent is 4200 dollars.'),
            ('notice.txt', b'The notice period is 45 days.'),
        )
        body = response.get_json()
        self.assertEqual(response.status_code, 200, body)
        self.assertEqual(body['batch_results']['files_processed'], 2)
        self.assertRegex(body['session_id'], r'^.{8}\.\.\.$')

        self.assertEqual(self.final_status()['status'], 'ready')
        answer = self.ask('What are the rent and the notice period?').get_json()['result']
        self.assertIn('4200 dollars', answer)
        self.assertIn('45 days', answer)

    def test_reports_files_that_were_left_out(self):
        response = self.upload_batch(
            ('good.txt', b'The monthly rent is 4200 dollars.'),
            ('fake.pdf', b'this is not a pdf'),
            ('empty.txt', b'   '),
            ('tool.exe', b'MZ'),
        )
        results = response.get_json()['batch_results']
        self.assertEqual(response.status_code, 200)
        self.assertEqual((results['files_processed'], results['total_files']), (1, 4))
        self.assertCountEqual(results['failed_files'], ['fake.pdf', 'empty.txt', 'tool.exe'])
        self.assertNotIn('fake.pdf', [name for _, _, names in os.walk(server.upload_dir) for name in names])
        self.assertIn('4200 dollars', self.ask('How much is the rent?').get_json()['result'])

    def test_files_with_the_same_name_keep_their_own_result(self):
        body = self.upload_batch(
            ('same.txt', b'The monthly rent is 4200 dollars.'),
            ('same.txt', b'  '),
            ('same.txt', b'The notice period is 45 days.'),
        ).get_json()
        results = body['batch_results']
        self.assertEqual([file['filename'] for file in body['file_info']], ['same.txt', 'same_1.txt', 'same_2.txt'])
        self.assertEqual(results['failed_files'], ['same_1.txt'])
        self.assertEqual(
            {name: details['success'] for name, details in results['processing_results'].items()},
            {'same.txt': True, 'same_1.txt': False, 'same_2.txt': True},
        )

    def test_analytics_groups_by_extension_not_by_name(self):
        self.upload_batch(
            ('contract.txt', b'The monthly rent is 4200 dollars.'),
            ('policy.txt', b'The notice period is 45 days.'),
        )
        self.assertEqual(self.analytics()['documents_by_type'], {'Text Documents': 2})

    def test_analytics_counts_every_processed_file(self):
        self.upload_batch(
            ('blank.txt', b'  '),
            ('rent.txt', b'The monthly rent is 4200 dollars.'),
            ('notice.txt', b'The notice period is 45 days.'),
        )
        analytics = self.analytics()
        self.assertEqual((analytics['total_documents'], analytics['processed_documents']), (2, 2))
        self.assertEqual(analytics['documents_by_type'], {'Text Documents': 2})
        documents = analytics['recent_documents']
        self.assertEqual([doc['fileName'] for doc in documents], ['rent.txt', 'notice.txt'])
        self.assertEqual([doc['fileSize'] for doc in documents], [33, 29])
        self.assertEqual(len({doc['id'] for doc in documents}), 2)

    def test_rejected_uploads_leave_nothing_on_disk(self):
        before = os.listdir(server.upload_dir)
        self.client.post('/upload_file', data={'file': (io.BytesIO(b'not a pdf'), 'one.pdf')})
        self.upload_batch(('one.pdf', b'not a pdf'), ('two.pdf', b'not a pdf'))
        self.upload_batch(('blank1.txt', b' '), ('blank2.txt', b'\n'))
        self.assertCountEqual(os.listdir(server.upload_dir), before)

    def test_rejects_a_batch_whose_content_does_not_match(self):
        response = self.upload_batch(('one.pdf', b'not a pdf'), ('two.pdf', b'not a pdf'))
        self.assertEqual(response.status_code, 400)
        self.assertIn('one.pdf', response.get_json()['message'])

    def test_explains_a_batch_without_any_text(self):
        response = self.upload_batch(('blank1.txt', b' '), ('blank2.txt', b'\n'))
        self.assertEqual(response.get_json()['status'], 'failed')
        self.assertIn('No text could be read', response.get_json()['message'])


if __name__ == '__main__':
    unittest.main()
