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

    def ask(self, question):
        return self.client.post('/ask_ai', json={'prompt': question})


class TestSingleUpload(UploadFlowTestCase):

    def test_answers_from_the_uploaded_document(self):
        self.upload('lease.txt', b'The monthly rent is 4200 dollars.')
        self.assertEqual(self.final_status()['status'], 'ready')
        self.assertIn('4200 dollars', self.ask('How much is the rent?').get_json()['result'])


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
        self.assertFalse(os.path.exists(os.path.join(server.upload_dir, 'fake.pdf')))
        self.assertIn('4200 dollars', self.ask('How much is the rent?').get_json()['result'])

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
