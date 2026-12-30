"""
Tests for the text cleanup, the OCR fallback and the in-memory search.

No API key, model download or OCR engine is needed: embeddings and OCR are stubbed.
"""

import os
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

try:
    import numpy as np
    from PIL import Image
    from langchain_core.documents import Document
    from rag.chunk_documents import ChunkDocuments
    from rag.data_loader import LoadDocuments
    from rag.embedding import EmbeddingsCreator, FakeEmbeddings
    from rag.retriever import Retriever, SimpleRetriever
    # easyocr pulls in torch; the text cleanup under test does not use it
    with patch.dict(sys.modules, {'easyocr': MagicMock()}):
        from rag.easyocr_implementation import EasyOCRProcessor
    IMPORTS_AVAILABLE = True
except ImportError as e:
    IMPORTS_AVAILABLE = False
    IMPORT_ERROR = str(e)


class ChromaLikeEmbedding:
    """Same call contract as ChromaDB's default function: one vector per item of the input."""

    WORDS = ('payment', 'terminate', 'confidential')

    def __call__(self, input):
        return [np.array([t.lower().count(w) for w in self.WORDS] + [0.1], dtype=np.float32) for t in input]

    def embed_query(self, input):
        return self(input)


def creator_with(model, cache_dir):
    creator = EmbeddingsCreator(cache_dir=cache_dir)
    creator._embeddings_model = model
    return creator


@unittest.skipUnless(IMPORTS_AVAILABLE, "text and search dependencies not installed")
class TestChunkCleanup(unittest.TestCase):

    def _clean(self, text):
        return ChunkDocuments([Document(page_content=text)]).chunk_documents()[0].page_content

    def test_ordinary_words_stay_whole(self):
        text = ("information within without therefore Action Agreements Days Lawyer "
                "otherwise thank company format")
        self.assertIn(text, self._clean(text))

    def test_known_joined_words_are_split(self):
        cleaned = self._clean("Daymeans priorto afteritis meansany anyday otherthan")
        self.assertIn("Day means prior to after it is means any any day other than", cleaned)


@unittest.skipUnless(IMPORTS_AVAILABLE, "text and search dependencies not installed")
class TestEasyOCRCleanup(unittest.TestCase):

    def _clean(self, text):
        return object.__new__(EasyOCRProcessor)._clean_text(text)

    def test_ordinary_words_stay_whole(self):
        text = "Seluruh nilai Pasal1 Section II.3 return government"
        self.assertEqual(self._clean(text), text)

    def test_misread_digits_are_fixed_inside_numbers(self):
        self.assertEqual(self._clean("l00.000 2S0 I0 1O0 RpS00.000"), "100.000 250 10 100 Rp 500.000")


@unittest.skipUnless(IMPORTS_AVAILABLE, "text and search dependencies not installed")
class TestSearch(unittest.TestCase):

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name

    def test_query_embedding_is_one_cacheable_vector(self):
        creator = creator_with(ChromaLikeEmbedding(), self.dir)
        first = creator.embed_query_cached("payment terms")
        self.assertEqual([round(v, 1) for v in first], [1.0, 0.0, 0.0, 0.1])
        creator._embeddings_model = None  # a second call must come from the cache file
        with patch.object(creator, 'create_embeddings', side_effect=AssertionError("cache miss")):
            self.assertEqual(creator.embed_query_cached("payment terms"), first)

    def test_native_embed_query_still_gets_the_plain_string(self):
        fake = FakeEmbeddings(embedding_dim=8)
        creator = creator_with(fake, self.dir)
        self.assertEqual(creator.embed_query_cached("payment"), fake.embed_query("payment"))

    def test_cache_files_do_not_keep_the_text(self):
        creator_with(ChromaLikeEmbedding(), self.dir).embed_query_cached("payment terms")
        for name in os.listdir(self.dir):
            with open(os.path.join(self.dir, name)) as f:
                self.assertNotIn("payment", f.read())

    def test_semantic_search_ranks_by_the_question(self):
        docs = [Document(page_content=t) for t in (
            "Payment is due in 30 days.",
            "Either party may terminate early.",
            "Confidential data stays private.",
        )]
        retriever = SimpleRetriever(docs, creator_with(ChromaLikeEmbedding(), self.dir))
        self.assertIn("Payment", retriever._semantic_search("when is payment due?")[0][0].page_content)

    def test_keyword_search_works_for_short_documents(self):
        texts = ("Rent falls due monthly.", "Either party may terminate early.",
                 "Confidential data stays private.", "Disputes go to arbitration.")
        for count in (1, 2, 3, 4):
            docs = [Document(page_content=t) for t in texts[:count]]
            retriever = SimpleRetriever(docs, creator_with(ChromaLikeEmbedding(), self.dir))
            for doc, word in zip(docs, ('rent', 'terminate', 'confidential', 'arbitration')):
                with self.subTest(chunks=count, word=word):
                    self.assertEqual([found[0] for found in retriever._keyword_search(word)], [doc])

    def test_longer_documents_keep_the_term_frequency_limits(self):
        docs = [Document(page_content=t) for t in (
            "contract rent", "contract rent", "contract notice", "contract notice", "contract unique",
        )]
        retriever = SimpleRetriever(docs, creator_with(ChromaLikeEmbedding(), self.dir))
        terms = retriever._tfidf_vectorizer.get_feature_names_out()
        # "contract" is in every chunk, "unique" in only one
        self.assertEqual(list(terms), ['contract notice', 'contract rent', 'notice', 'rent'])

    def test_get_retriever_serves_the_qa_chain_from_memory(self):
        docs = [Document(page_content=t) for t in (
            "Section IV.15 - Either party may terminate.",
            "Section II.3 - Payment schedule.",
        )]
        with patch.object(Retriever, "_create_chromadb_retriever") as chroma:
            retriever = Retriever(docs, creator_with(ChromaLikeEmbedding(), self.dir), self.dir).get_retriever()
        chroma.assert_not_called()  # one collection shared by all sessions
        self.assertIsInstance(retriever, SimpleRetriever)
        self.assertEqual(retriever._chunks, docs)  # read by session_manager.get_session_documents
        found = retriever.get_relevant_documents("payment schedule")  # called by the QA chain
        self.assertIn("Section II.3", found[0].page_content)

    def _search(self, docs, query):
        return SimpleRetriever(docs, creator_with(ChromaLikeEmbedding(), self.dir)).get_relevant_documents(query)

    def test_named_clause_comes_first_despite_other_clauses(self):
        docs = [Document(page_content=f"Section I.{n} - payment payment terms.") for n in range(1, 20)]
        docs.append(Document(page_content="Section II.3 - Late fees."))
        found = self._search(docs, "payment under Section II.3")
        self.assertIs(found[0], docs[-1])
        self.assertEqual(len({id(doc) for doc in found}), 8)
        self.assertEqual(len(self._search(docs[-3:], "payment under Section II.3")), 3)  # no chunk twice

    def test_only_the_named_clause_is_boosted(self):
        docs = [Document(page_content=t) for t in ("Pasal 9 payment", "Pasal 5 payment")]
        retriever = SimpleRetriever(docs, creator_with(ChromaLikeEmbedding(), self.dir))
        ranked = retriever._apply_contract_boosting([(docs[0], 1.0, 'hybrid'), (docs[1], 0.9, 'hybrid')], "pasal 5")
        self.assertEqual(ranked, docs[::-1])

    def test_question_without_a_clause_keeps_the_ranking(self):
        docs = [Document(page_content=t) for t in ("Pasal 1 terminate", "Pasal 2 payment", "Pasal 3 confidential")]
        self.assertEqual(self._search(docs, "payment")[0], docs[1])

    def test_end_of_a_long_pasal_reaches_the_model(self):
        clause = ("({n}) Penyewa wajib melaksanakan kewajiban nomor {n} dalam Pasal {p} ini dengan itikad baik, "
                  "tepat waktu, dan sesuai ketentuan sebagaimana dimaksud dalam Pasal 5 ayat (1) Perjanjian ini, "
                  "serta memberitahukan pelaksanaannya kepada Pemberi Sewa secara tertulis.\n")
        text = "PERJANJIAN SEWA MENYEWA\n\n" + "\n".join(
            f"PASAL {p}\nKETENTUAN {p}\n" + "".join(clause.format(n=n, p=p) for n in range(1, 10 if p == 5 else 5))
            for p in range(1, 13)
        ).replace("kewajiban nomor 9 dalam", "pembayaran denda 0,1% per hari dalam")
        docs = [Document(page_content=text, metadata={'source': '/tmp/sewa.txt'})]
        chunks = ChunkDocuments(docs).chunk_documents(chunk_size=1200, chunk_overlap=200)
        found = self._search(chunks, "apa isi Pasal 5 ayat (9)?")
        # test_simple_direct_qa.py sends the first five results, cut to 4000 characters
        context = "\n\n".join(doc.page_content for doc in found[:5])[:4000]
        self.assertIn("PASAL 5 KETENTUAN 5", context)
        self.assertIn("(9) Penyewa wajib melaksanakan pembayaran denda 0,1% per hari", context)


@unittest.skipUnless(IMPORTS_AVAILABLE, "text and search dependencies not installed")
class TestImageWithoutReadableText(unittest.TestCase):

    def test_failed_ocr_loads_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, 'blank.png')
            Image.new('RGB', (40, 40), 'white').save(path)
            loader = LoadDocuments(path)
            for error in (None, RuntimeError("engine crashed")):
                with self.subTest(error=error), \
                        patch.object(loader, '_extract_with_easyocr', return_value=None), \
                        patch.object(loader, '_check_tesseract', return_value=False), \
                        patch.object(loader, '_extract_with_kerasocr', return_value=None, side_effect=error):
                    self.assertIsNone(loader._extract_text_from_image(path))
                    self.assertEqual(loader.load_document(), [])

    def test_only_the_uploaded_image_stays_in_its_folder(self):
        for case, outcome in (('no text', {'return_value': []}), ('error', {'side_effect': RuntimeError('ocr')})):
            readtext = MagicMock(**outcome)
            easyocr = MagicMock(Reader=lambda *args, **kwargs: MagicMock(readtext=readtext))
            with self.subTest(case=case), tempfile.TemporaryDirectory() as folder:
                path = os.path.join(folder, 'scan.png')
                Image.new('RGB', (40, 40), 'white').save(path)
                loader = LoadDocuments(path)
                with patch.dict(sys.modules, {'easyocr': easyocr}), \
                        patch('rag.easyocr_implementation.easyocr', easyocr), \
                        patch.object(loader, '_check_tesseract', return_value=False), \
                        patch.object(loader, '_extract_with_kerasocr', return_value=None):
                    self.assertEqual(loader.load_document(), [])
                self.assertEqual(readtext.call_count, 9)  # six edited copies, then three basic attempts
                self.assertEqual(os.listdir(folder), ['scan.png'])


if __name__ == '__main__':
    unittest.main(verbosity=2)
