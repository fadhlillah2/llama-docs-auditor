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
import threading
import time
import unittest
from contextlib import contextmanager
from datetime import datetime, timedelta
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
    with mock.patch.dict(os.environ, {
        'GROQ_API_KEY': 'gsk_' + 'x' * 40, 'FLASK_ENV': 'development', 'SESSION_TIMEOUT_MINUTES': '45',
    }):
        import rag_pipeline
        import server
        from embedding import FakeEmbeddings
        from werkzeug.utils import secure_filename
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

    @contextmanager
    def held_processing(self):
        """Keep uploads in processing until the yielded event is set; also yields the files being read."""
        release, reading = threading.Event(), []
        load_document = rag_pipeline.LoadDocuments.load_document

        def wait_then_load(loader):
            reading.append(loader.uploaded_files)
            release.wait(5)
            return load_document(loader)

        with mock.patch.object(rag_pipeline.LoadDocuments, 'load_document', wait_then_load):
            try:
                yield release, reading
            finally:
                release.set()
                self.wait_for(lambda: not self.processing_sessions())

    def processing_sessions(self):
        return [data for data in list(server.session_manager.sessions.values()) if data.processing]

    def wait_for(self, condition):
        deadline = time.time() + 10
        while not condition():
            self.assertLess(time.time(), deadline, 'timed out')
            time.sleep(0.02)

    def session_id(self):
        with self.client.session_transaction() as cookie:
            return cookie['rag_session_id']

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
        both_reading = threading.Barrier(2, timeout=5)  # passes only when both uploads are processed at once
        load_document = rag_pipeline.LoadDocuments.load_document

        def load_together(loader):
            both_reading.wait()
            return load_document(loader)

        with mock.patch.object(rag_pipeline.LoadDocuments, 'load_document', load_together):
            self.client = first
            self.upload('lease.txt', b'The monthly rent is 4200 dollars.')
            self.client = second
            self.upload('lease.txt', b'The monthly rent is 9900 dollars.')
            self.final_status()
            self.client = first
            self.final_status()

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
        self.wait_for(lambda: not self.processing_sessions())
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


class TestProcessingLeavesOthersFree(UploadFlowTestCase):

    def test_ready_visitor_is_served_while_another_upload_is_processed(self):
        self.upload('lease.txt', b'The monthly rent is 4200 dollars.')
        self.assertEqual(self.final_status()['status'], 'ready')
        ready, waiting = self.client, server.app.test_client()

        with self.held_processing() as (release, reading):
            self.client = waiting
            self.upload('slow.txt', b'The notice period is 45 days.')
            self.wait_for(lambda: reading)

            self.client = ready
            self.assertEqual(self.client.get('/status').get_json()['status'], 'ready')
            self.assertIn('4200 dollars', self.ask('How much is the rent?').get_json()['result'])
            self.client = waiting
            self.assertEqual(self.client.get('/status').get_json()['status'], 'processing')

            release.set()
            self.assertEqual(self.final_status()['status'], 'ready')

    def test_session_removed_during_processing_stays_removed(self):
        with self.held_processing() as (release, reading):
            self.upload('lease.txt', b'The monthly rent is 4200 dollars.')
            self.wait_for(lambda: reading)
            server.session_manager.cleanup_session(self.session_id())
            self.assertTrue(os.path.exists(reading[0]))  # still being read

            release.set()
            self.wait_for(lambda: not os.path.exists(os.path.dirname(reading[0])))
            self.assertEqual(self.client.get('/status').status_code, 404)

    def test_session_does_not_expire_during_processing(self):
        with self.held_processing() as (release, reading):
            self.upload('lease.txt', b'The monthly rent is 4200 dollars.')
            self.wait_for(lambda: reading)
            with mock.patch.object(server.session_manager, 'session_timeout', timedelta(0)):
                server.session_manager.cleanup_all_sessions()
            release.set()
            self.assertEqual(self.final_status()['status'], 'ready')

    def test_a_session_is_processed_once(self):
        with self.held_processing() as (_, reading):
            self.upload('lease.txt', b'The monthly rent is 4200 dollars.')
            self.wait_for(lambda: reading)
            self.assertFalse(server.session_manager.initialize_qa_chain(self.session_id()))
            self.assertEqual(len(reading), 1)

    def test_a_library_that_exits_does_not_leave_the_session_processing(self):
        with mock.patch.object(rag_pipeline.LoadDocuments, 'load_document', side_effect=SystemExit):
            self.upload('lease.txt', b'The monthly rent is 4200 dollars.')
            self.assertEqual(self.final_status()['status'], 'failed')

    def test_embedding_model_is_downloaded_once(self):
        downloads, downloaded = [], threading.Event()

        def embed(texts):  # like the ChromaDB default model, which downloads itself on first use
            if not downloaded.is_set():
                downloads.append(threading.get_ident())
                time.sleep(0.2)
                downloaded.set()
            return [[1.0, 0.0] for _ in texts]

        with mock.patch.object(rag_pipeline.EmbeddingsCreator, 'create_embeddings', lambda self: embed):
            threads = [threading.Thread(target=rag_pipeline.EmbeddingsCreator().embed_documents, args=(['text'],))
                       for _ in range(2)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
        self.assertEqual(len(downloads), 1)


class TestUploadDuringAnotherRequest(UploadFlowTestCase):

    @contextmanager
    def held(self, target, name):
        """Make target.name wait until the yielded release event is set; started tells that it was called."""
        started, release = threading.Event(), threading.Event()
        original = getattr(target, name)

        def wait_then_call(*args):
            started.set()
            release.wait(10)
            return original(*args)

        with mock.patch.object(target, name, wait_then_call):
            try:
                yield started, release
            finally:
                release.set()

    def upload_during(self, send, started, release, name, content):
        """Upload while send waits in the same browser session, and return the response of send."""
        browser = server.app.test_client()
        browser.set_cookie('session', self.client.get_cookie('session').value)
        responses = []
        thread = threading.Thread(target=lambda: responses.append(send(browser)))
        thread.start()
        try:
            self.assertTrue(started.wait(5))
            self.upload(name, content)
            self.assertEqual(responses, [])
        finally:
            release.set()
            thread.join(10)
        return responses[0]

    def assert_active(self, name, text):
        status = self.final_status()
        self.assertEqual((status['status'], status['session_info']['file_name']), ('ready', name))
        self.assertIn(text, self.ask('How much is the rent?').get_json()['result'])

    def test_slow_answer_does_not_bring_back_the_old_document(self):
        model = SimpleNamespace(invoke=lambda messages: SimpleNamespace(content=str(messages)))
        with self.held(model, 'invoke') as (started, release):
            with mock.patch.object(EchoChatModel, 'initialize_chat_model', lambda self: model):
                self.upload('old.txt', b'The monthly rent is 4200 dollars.')
                self.assertEqual(self.final_status()['status'], 'ready')
            response = self.upload_during(
                lambda browser: browser.post('/ask_ai', json={'prompt': 'How much is the rent?'}),
                started, release, 'new.txt', b'The monthly rent is 9900 dollars.',
            )
        self.assertEqual(response.status_code, 200)
        self.assertIn('4200 dollars', response.get_json()['result'])
        self.assert_active('new.txt', '9900 dollars')

    def test_other_slow_routes_do_not_bring_back_the_old_document(self):
        for route, target, name in (
            ('/status', server.session_manager, 'get_session_info'),
            ('/session/info', server.session_manager, 'get_session_info'),
            ('/analytics_data', server, 'format_file_size'),
        ):
            with self.subTest(route=route):
                server.rate_limiter.requests.clear()
                self.upload('old.txt', b'The monthly rent is 4200 dollars.')
                self.assertEqual(self.final_status()['status'], 'ready')
                with self.held(target, name) as (started, release):
                    response = self.upload_during(
                        lambda browser: browser.get(route),
                        started, release, 'new.txt', b'The monthly rent is 9900 dollars.',
                    )
                self.assertEqual(response.status_code, 200)
                self.assert_active('new.txt', '9900 dollars')


class TestCancelledUpload(UploadFlowTestCase):

    RENT, NOTICE = b'The monthly rent is 4200 dollars.', b'The notice period is 45 days.'

    def setUp(self):
        super().setUp()
        server.cancelled_uploads.clear()

    def upload_with_id(self, name, content, upload_id):
        response = self.client.post('/upload_file', data={'file': (io.BytesIO(content), name), 'upload_id': upload_id})
        self.assertEqual(response.status_code, 201, response.get_json())

    def cancel(self, upload_id):
        response = self.client.post('/cancel_upload', json={'upload_id': upload_id})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()['status'], 'success')

    def assert_first_document_answers(self):
        self.assertEqual(self.final_status()['session_info']['file_name'], 'first.txt')
        self.assertEqual(self.client.get('/session/info').get_json()['session_info']['file_name'], 'first.txt')
        self.assertEqual([doc['fileName'] for doc in self.analytics()['recent_documents']], ['first.txt'])
        answer = self.ask('How much is the rent?')
        self.assertEqual(answer.status_code, 200)
        self.assertIn('4200 dollars', answer.get_json()['result'])

    def test_first_document_answers_after_a_cancel_during_processing(self):
        self.upload_with_id('first.txt', self.RENT, 'one')
        self.assertEqual(self.final_status()['status'], 'ready')
        with self.held_processing() as (release, reading):
            self.upload_with_id('second.txt', self.NOTICE, 'two')
            self.wait_for(lambda: reading)
            self.cancel('two')
            self.assert_first_document_answers()
            release.set()
            self.wait_for(lambda: not os.path.exists(os.path.dirname(reading[0])))
        self.assert_first_document_answers()

    def test_first_document_answers_after_cancels_of_ready_uploads(self):
        self.upload('first.txt', self.RENT)
        self.assertEqual(self.final_status()['status'], 'ready')
        before = os.listdir(server.upload_dir)
        for upload_id in ('two', 'three'):
            self.upload_with_id('second.txt', self.NOTICE, upload_id)
            self.assertEqual(self.final_status()['session_info']['file_name'], 'second.txt')
            self.cancel(upload_id)
            self.assert_first_document_answers()
            self.assertCountEqual(os.listdir(server.upload_dir), before)

    def test_batch_cancelled_during_processing_leaves_the_next_upload_active(self):
        self.upload('other.txt', self.NOTICE)
        self.assertEqual(self.final_status()['status'], 'ready')
        before = os.listdir(server.upload_dir)
        browser = server.app.test_client()
        browser.set_cookie('session', self.client.get_cookie('session').value)
        with self.held_processing() as (release, reading):
            thread = threading.Thread(target=lambda: browser.post('/upload_batch', data={
                'files': [(io.BytesIO(self.NOTICE), 'a.txt'), (io.BytesIO(self.NOTICE), 'b.txt')], 'upload_id': 'batch',
            }))
            thread.start()
            self.wait_for(lambda: reading)
            self.cancel('batch')
            self.upload('first.txt', self.RENT)
            release.set()
            thread.join(10)
        browser_session = browser.get_cookie('session').value
        self.assertEqual(browser_session, self.client.get_cookie('session').value)
        self.assert_first_document_answers()
        self.assertEqual(len(os.listdir(server.upload_dir)), len(before) + 1)  # only first.txt was added

    def test_question_after_the_only_upload_is_cancelled(self):
        self.upload_with_id('first.txt', self.RENT, 'one')
        self.assertEqual(self.final_status()['status'], 'ready')
        self.cancel('one')
        answer = self.ask('How much is the rent?')
        self.assertEqual((answer.status_code, answer.get_json()['status']), (400, 'no_session'))
        self.assertIn('No active session', answer.get_json()['error'])

    def test_upload_after_a_cancel_is_active(self):
        self.upload_with_id('other.txt', self.NOTICE, 'one')
        self.cancel('one')
        self.upload_with_id('first.txt', self.RENT, 'two')
        self.assert_first_document_answers()

    def test_bad_upload_ids_are_refused(self):
        for body in ({}, [], {'upload_id': ''}, {'upload_id': 'x' * 65}, {'upload_id': 7}, {'upload_id': None}):
            with self.subTest(body=body):
                self.assertEqual(self.client.post('/cancel_upload', json=body).status_code, 400)
        self.assertEqual(self.client.post('/cancel_upload', data='text').status_code, 400)
        self.cancel('x' * 64)


class TestSessionTimeout(UploadFlowTestCase):
    """The server is imported with SESSION_TIMEOUT_MINUTES=45."""

    def setUp(self):
        super().setUp()
        self.upload('lease.txt', b'The monthly rent is 4200 dollars.')
        self.assertEqual(self.final_status()['status'], 'ready')

    @contextmanager
    def minutes_later(self, minutes):
        """Move the clocks of the session manager and of the Flask session store."""
        shifted = SimpleNamespace(now=lambda: datetime.now() + timedelta(minutes=minutes))
        with mock.patch('session_manager.datetime', shifted), \
                mock.patch('cachelib.file.time', lambda: time.time() + minutes * 60):
            yield

    def test_visitor_who_keeps_asking_keeps_the_session(self):
        for minutes in range(40, 25 * 60, 40):
            server.rate_limiter.requests.clear()
            with self.minutes_later(minutes):
                self.assertEqual(self.ask('How much is the rent?').status_code, 200, f'after {minutes} minutes')

    def test_idle_visitor_is_told_that_the_session_expired(self):
        with self.minutes_later(46):
            answer = self.ask('How much is the rent?')
        self.assertEqual((answer.status_code, answer.get_json()['status']), (400, 'session_expired'))


class TestRateLimits(UploadFlowTestCase):

    def test_questions_do_not_use_up_the_uploads(self):
        for _ in range(5):
            self.assertEqual(self.ask('How much is the rent?').status_code, 400)
        self.upload('lease.txt', b'The monthly rent is 4200 dollars.')
        self.assertEqual(self.final_status()['status'], 'ready')

    def test_each_limit_still_applies(self):
        limiter = server.RateLimiter()
        for kind, limit in (('upload', 5), ('query', 30), ('general', 100)):
            with self.subTest(kind=kind):
                results = [limiter.is_allowed('10.0.0.1', kind)[0] for _ in range(limit + 1)]
                self.assertEqual(results, [True] * limit + [False])
                self.assertTrue(limiter.is_allowed('10.0.0.2', kind)[0])


class TestModelFailure(UploadFlowTestCase):

    def setUp(self):
        super().setUp()
        failing_model = SimpleNamespace(invoke=mock.Mock(side_effect=RuntimeError('secret detail')))
        patcher = mock.patch.object(EchoChatModel, 'initialize_chat_model', lambda self: failing_model)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.upload('lease.txt', b'Article 7: the monthly rent is 4200 dollars.')
        self.assertEqual(self.final_status()['status'], 'ready')

    def test_is_reported_as_an_error_without_internals(self):
        response = self.ask('How much is the rent?')
        self.assertEqual(response.status_code, 500)
        self.assertEqual(
            response.get_json()['error'],
            'Something went wrong while answering your question. Please try again.',
        )
        self.assertNotIn('result', response.get_json())
        self.assertNotIn('secret detail', response.get_data(as_text=True))
        self.assertEqual(self.final_status()['session_info']['performance_stats']['errors'], 1)

    def test_section_text_does_not_need_the_model(self):
        response = self.ask('What does article 7 say?')
        self.assertEqual(response.status_code, 200)
        self.assertIn('4200 dollars', response.get_json()['result'])


class TestRemovedAnalysis(UploadFlowTestCase):

    def test_document_analysis_route_is_gone(self):
        self.upload('lease.txt', b'The monthly rent is 4200 dollars.')
        self.assertEqual(self.final_status()['status'], 'ready')
        self.assertEqual(self.client.get('/document_analysis').status_code, 404)


class TestFileNames(UploadFlowTestCase):

    NAMES = {
        '合同.txt': '合同.txt',
        'عقد الإيجار.txt': 'عقد_الإيجار.txt',
        'Договор 2024.txt': 'Договор_2024.txt',
        '契約書（最終版）.txt': '契約書（最終版）.txt',
        'किराया अनुबंध.txt': 'किराया_अनुबंध.txt',
        'Re\u0301sume\u0301.txt': 'R\u00e9sum\u00e9.txt',
        '📄 lease.TXT': '📄_lease.TXT',
        '📄.txt': '📄.txt',
        '.txt': 'document.txt',
        '???.txt': 'document.txt',
    }

    def test_single_upload_keeps_the_name(self):
        for name, expected in self.NAMES.items():
            with self.subTest(name=name):
                server.rate_limiter.requests.clear()
                response = self.client.post('/upload_file', data={'file': (io.BytesIO(b'Rent: 4200 dollars.'), name)})
                self.assertEqual((response.status_code, response.get_json().get('file_name')), (201, expected))
                self.assertEqual(self.final_status()['status'], 'ready')
                self.assertEqual(self.analytics()['recent_documents'][0]['fileName'], expected)

    def test_batch_keeps_the_names(self):
        response = self.upload_batch(
            ('合同.txt', b'The monthly rent is 4200 dollars.'),
            ('合同.txt', b'The notice period is 45 days.'),
            ('Договор.txt', b'  '),
            ('عقد.pdf', b'not a pdf'),
        )
        body = response.get_json()
        self.assertEqual(response.status_code, 200, body)
        self.assertEqual([file['filename'] for file in body['file_info']], ['合同.txt', '合同_1.txt', 'Договор.txt'])
        self.assertCountEqual(body['batch_results']['processing_results'], ['合同.txt', '合同_1.txt', 'Договор.txt'])
        self.assertCountEqual(body['batch_results']['failed_files'], ['عقد.pdf', 'Договор.txt'])
        self.assertEqual([doc['fileName'] for doc in self.analytics()['recent_documents']], ['合同.txt', '合同_1.txt'])

    def test_long_names_fit_the_file_system(self):
        name = '合' * 200 + '.txt'
        self.upload(name, b'The monthly rent is 4200 dollars.')
        self.assertEqual(self.final_status()['status'], 'ready')

        response = self.upload_batch(*[(name, b'The monthly rent is 4200 dollars.')] * 3)
        self.assertEqual(response.status_code, 200, response.get_json())
        names = [file['filename'] for file in response.get_json()['file_info']]
        self.assertEqual(len(set(names)), 3)
        for saved, ending in zip(names, ('合.txt', '合_1.txt', '合_2.txt')):
            self.assertTrue(saved.endswith(ending), saved)

    def test_ascii_names_stay_as_they_were(self):
        for name in (
            'lease.pdf', 'My lease (final) v1.2.PDF', 'my .pdf', '__a__b_.docx', '../../etc/passwd.txt', 'a/b\\c.txt',
            '..hidden.txt', '-rf.txt', 'a...txt', "<b>'x'&y</b>.txt", 'a\tb\r\nc\x00d\x1be.txt', 'a' * 251 + '.pdf',
        ):
            with self.subTest(name=name):
                self.assertEqual(server.safe_filename(name), secure_filename(name))

    def test_unsafe_characters_are_removed(self):
        for name, expected in {
            '../../合同.pdf': '合同.pdf',
            '合/../同.pdf': '合_.._同.pdf',
            '/.pdf': 'document.pdf',
            '...合同.pdf': '合同.pdf',
            '合\x00\n\x7f同\\.pdf': '合_同.pdf',
            '合\u202efdp.\u2028\u200b同.pdf': '合fdp._同.pdf',
            '\ud800.pdf': 'document.pdf',
        }.items():
            with self.subTest(name=ascii(name)):
                self.assertEqual(server.safe_filename(name), expected)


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
