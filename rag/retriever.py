import gc
import re
import time
from langchain_text_splitters import RecursiveCharacterTextSplitter
from langchain_core.documents import Document
from langchain_core.retrievers import BaseRetriever
from langchain_core.callbacks.manager import CallbackManagerForRetrieverRun
from typing import List, Any, Dict, Optional
import numpy as np
from sklearn.metrics.pairwise import cosine_similarity
from sklearn.feature_extraction.text import TfidfVectorizer

# Section reference forms, most specific first so the longest match wins.
# Single source of truth: boosting and the exact search both read this list.
SECTION_PATTERNS = [
    r'Section\s+[IVX]+\.\d+',      # Section IV.15, Section II.3, etc.
    r'Article\s+[IVX]+\b',         # Article IV, Article II, etc.
    r'[IVX]+\.\d+',                # IV.15, II.3, etc.
    r'Section\s+[A-Za-z]+\.\d+',   # Section A.1, Section B.2, etc.
    r'\bPasal\s*\d+[A-Z]?\b',      # Pasal 5, PASAL 12, Pasal 5A, etc.
    r'\bAyat[\s(]*\d+\b\)?',       # ayat (2), ayat 2, etc.
]


# A reference right after one of these is a mention, not a heading
MENTION_WORDS = (
    'dalam|pada|dan|atau|dengan|dari|oleh|sesuai|menurut|berdasarkan|ketentuan|mengenai|bunyi|terhadap|atas'
    r'|kepada|termasuk|melanggar|lihat|memenuhi|merujuk|kecuali|diatur|ditentukan|dimaksud|jo\.?'
    '|see|under|of|in|to|and|or|with'
)


def extract_section_references(query: str) -> List[str]:
    """Return every section reference the query names, longest match first.

    Replaces the previous hard-coded `if 'IV.15' in query` check, which only
    ever fired for one clause from a sample contract.
    """
    references = []
    seen = set()
    for pattern in SECTION_PATTERNS:
        for found in re.findall(pattern, query, re.IGNORECASE):
            key = re.sub(r'\s+', ' ', found).strip().lower()
            if key and key not in seen:
                seen.add(key)
                references.append(found)
    # An ayat is part of its pasal; on its own it would match the ayat of every other pasal
    if any(reference.lower().startswith('pasal') for reference in references):
        references = [reference for reference in references if not reference.lower().startswith('ayat')]
    return references


def _reference_regex(reference: str) -> str:
    """Match this reference only, with any spacing or brackets: "Pasal 1" is not "Pasal 10"."""
    parts = re.split(r'[\s()]+|(?<=[A-Za-z])(?=\d)', reference.strip('() '))
    return r'(?<!\w)' + r'[\s(]*'.join(re.escape(part) for part in parts) + r'(?!\w)'


def _heading_start(regex: str, text: str, strict: bool = True) -> Optional[int]:
    """Where the first heading is. Chunks have no line breaks, so its neighbours tell it from a mention."""
    for match in re.finditer(regex, text, re.IGNORECASE):
        # "V.2" in "Section V.2" is judged by what comes before "Section"
        before = re.sub(r'Section\s*$', '', text[max(0, match.start() - 20):match.start()], flags=re.IGNORECASE)
        after = text[match.end():match.end() + 100]
        if re.search(rf'([,(/]|\b({MENTION_WORDS}))\s*$', before, re.IGNORECASE):
            continue
        if re.match(r'\s*([a-z,;)]|(?i:ayat))', after):
            continue
        # Mostly a citation of this or another text, but a clause without a title can start like this too
        if strict and re.match(r'\s*(Perjanjian ini|UU|Undang|KUH|Kitab)', after, re.IGNORECASE):
            continue
        # With no full stop before it, a heading shows by an uppercase PASAL or by a first item after a short title
        if (not re.search(r'[a-z)]\s*$', before) or re.match('[A-Z]{5}', match.group())
                or re.match(r'\s*(([A-Z][\w-]*|dan)\s+){0,6}\(?1[.)]', after)):
            return match.start()
    return None

class SimpleRetriever(BaseRetriever):
    """Custom retriever using cosine similarity with performance monitoring."""

    def __init__(self, documents, embedding):
        super().__init__()
        # Store documents as a private attribute without triggering Pydantic validation
        object.__setattr__(self, '_documents', documents)
        object.__setattr__(self, '_embedding', embedding)
        object.__setattr__(self, '_chunks', [])
        object.__setattr__(self, '_embeddings', [])
        object.__setattr__(self, '_query_cache', {})
        object.__setattr__(self, '_tfidf_vectorizer', None)
        object.__setattr__(self, '_tfidf_matrix', None)
        object.__setattr__(self, '_performance_stats', {
            'setup_time': 0,
            'total_queries': 0,
            'avg_query_time': 0,
            'cache_hits': 0,
            'semantic_searches': 0,
            'keyword_searches': 0,
            'hybrid_searches': 0
        })
        self._setup()
    
    def _setup(self):
        print("🔍 Starting retriever setup...")
        setup_start = time.time()
        
        # Documents are already chunked, so use them directly
        object.__setattr__(self, '_chunks', self._documents)
        print(f"✓ Using {len(self._chunks)} pre-chunked documents")
        
        # Create embeddings for all chunks using caching
        if self._chunks:
            print("🧠 Creating embeddings for chunks...")
            chunk_texts = [chunk.page_content for chunk in self._chunks]
            print(f"📊 Processing {len(chunk_texts)} chunk texts...")
            
            # Use appropriate embedding method
            if hasattr(self._embedding, 'embed_documents'):
                object.__setattr__(self, '_embeddings', self._embedding.embed_documents(chunk_texts))
            elif hasattr(self._embedding, '__call__'):
                # For ChromaDB DefaultEmbeddingFunction, use __call__ method
                object.__setattr__(self, '_embeddings', self._embedding(chunk_texts))
            elif hasattr(self._embedding, 'embed_documents_cached'):
                object.__setattr__(self, '_embeddings', self._embedding.embed_documents_cached(chunk_texts))
            else:
                raise AttributeError(f"Embedding function {type(self._embedding)} does not have embed_documents, embed_documents_cached, or __call__ method")
            
            print(f"✓ Created embeddings for {len(self._embeddings)} chunks")
            
            # Create TF-IDF vectorizer for keyword search
            print("📊 Setting up hybrid search capabilities...")
            self._setup_tfidf_search()
            
            # Cleanup memory after embedding creation
            gc.collect()
            print("🧹 Memory cleanup completed")
        else:
            print("⚠️ No chunks available for embedding")
        
        setup_time = time.time() - setup_start
        self._performance_stats['setup_time'] = setup_time
        print(f"✓ Retriever setup completed in {setup_time:.2f}s")
    
    def _setup_tfidf_search(self):
        """Setup TF-IDF vectorizer for keyword-based search."""
        try:
            if not self._chunks:
                return

            # Extract texts for TF-IDF
            chunk_texts = [chunk.page_content for chunk in self._chunks]

            # Create TF-IDF vectorizer optimized for legal documents
            # Under five chunks the frequency limits would drop most or all terms
            min_df, max_df = (1, 1.0) if len(chunk_texts) < 5 else (2, 0.8)
            object.__setattr__(self, '_tfidf_vectorizer', TfidfVectorizer(
                max_features=5000,
                stop_words='english',
                ngram_range=(1, 2),  # Include bigrams for legal terms
                min_df=min_df,  # Term must appear in at least min_df documents
                max_df=max_df,  # Ignore terms that appear in a larger share of documents
                lowercase=True,
                token_pattern=r'\b[A-Za-z][A-Za-z]+\b'  # Only alphabetic tokens
            ))

            object.__setattr__(self, '_tfidf_matrix', self._tfidf_vectorizer.fit_transform(chunk_texts))
            print(f"✓ TF-IDF setup complete with {self._tfidf_matrix.shape[1]} features")

        except Exception as e:
            print(f"⚠️ TF-IDF setup failed: {e}")
            object.__setattr__(self, '_tfidf_vectorizer', None)
            object.__setattr__(self, '_tfidf_matrix', None)
    
    def get_relevant_documents(self, query: str) -> List[Document]:
        """Public method for LangChain compatibility."""
        return self._get_relevant_documents(query)

    def _get_relevant_documents(self, query: str, *, run_manager: CallbackManagerForRetrieverRun = None) -> List[Document]:
        if not self._chunks or not self._embeddings:
            return []
        
        query_start = time.time()
        
        # Check cache first
        cache_key = f"hybrid_{query}"
        if cache_key in self._query_cache:
            self._performance_stats['cache_hits'] += 1
            self._performance_stats['total_queries'] += 1
            print(f"✓ Query result loaded from cache")
            return self._query_cache[cache_key]
        
        # Use hybrid search combining semantic and keyword approaches
        relevant_docs = self._hybrid_search(query)
        
        # Cache the result
        self._query_cache[cache_key] = relevant_docs
        
        # Update performance stats
        query_time = time.time() - query_start
        self._performance_stats['total_queries'] += 1
        self._performance_stats['hybrid_searches'] += 1
        self._update_avg_query_time(query_time)
        
        print(f"🔍 Hybrid search retrieved {len(relevant_docs)} relevant documents in {query_time:.2f}s")
        return relevant_docs
    
    def _hybrid_search(self, query: str, top_k: int = 8) -> List[Document]:
        """Perform hybrid search combining semantic and keyword-based retrieval."""
        print(f"🔍 HYBRID RETRIEVAL STARTED: Query='{query}'")
        print(f"   Available chunks: {len(self._chunks)}")

        # 1. Semantic search using embeddings - get more candidates for better synthesis
        semantic_results = self._semantic_search(query, top_k=15)  # Increased from 12

        # 2. Keyword search using TF-IDF (if available)
        keyword_results = []
        if self._tfidf_vectorizer and self._tfidf_matrix is not None:
            keyword_results = self._keyword_search(query, top_k=10)  # Increased from 8

        # 3. Combine and rank results
        if keyword_results:
            combined_results = self._combine_search_results(semantic_results, keyword_results, query)
            search_type = "hybrid"
        else:
            combined_results = semantic_results
            search_type = "semantic-only"

        # 4. Apply contract-specific boosting
        final_results_docs = self._apply_contract_boosting(combined_results, query)

        # 5. Chunks with a section the query names go first
        exact_matches = [doc for doc, _, _ in self._exact_section_search(query)]
        if exact_matches:
            search_type += "+exact"
        exact_ids = {id(doc) for doc in exact_matches}
        final_results = exact_matches + [doc for doc in final_results_docs if id(doc) not in exact_ids]

        # Return more results to allow context optimization to work better
        # The ConversationChain will handle limiting to appropriate context size
        num_results = min(top_k, len(final_results))
        print(f"   ✓ {search_type}: semantic={len(semantic_results)}, keyword={len(keyword_results)}")
        print(f"   ✓ Returning {num_results}/{len(final_results)} relevant documents")

        return final_results[:top_k]
    
    def _semantic_search(self, query: str, top_k: int = 8) -> List[tuple]:
        """Perform semantic search using embeddings."""
        try:
            print(f"🔍 DEBUG: Starting semantic search for query: '{query}'")
            print(f"🔍 DEBUG: Available chunks: {len(self._chunks)}")
            print(f"🔍 DEBUG: Available embeddings: {len(self._embeddings)}")

            # Get query embedding using caching if available
            if hasattr(self._embedding, 'embed_query_cached'):
                query_embedding = self._embedding.embed_query_cached(query)
            else:
                query_embedding = self._embedding.embed_query(query)

            print(f"🔍 DEBUG: Query embedding created with dimension: {len(query_embedding)}")

            # Calculate similarities - handle different embedding formats
            embeddings_array = np.array(self._embeddings)

            # Handle different embedding shapes
            if embeddings_array.ndim == 3:
                # If 3D, flatten to 2D
                embeddings_array = embeddings_array.reshape(embeddings_array.shape[0], -1)
            elif embeddings_array.ndim == 1:
                # If 1D, reshape to 2D
                embeddings_array = embeddings_array.reshape(1, -1)

            # Ensure query_embedding is also properly shaped
            query_array = np.array(query_embedding)
            if query_array.ndim == 1:
                query_array = query_array.reshape(1, -1)
            elif query_array.ndim > 2:
                query_array = query_array.flatten().reshape(1, -1)

            similarities = cosine_similarity(query_array, embeddings_array)[0]
            print(f"🔍 DEBUG: Similarities calculated: min={np.min(similarities):.3f}, max={np.max(similarities):.3f}")

            # Get top results with scores
            top_indices = np.argsort(similarities)[-top_k:][::-1]
            print(f"🔍 DEBUG: Top {len(top_indices)} indices: {top_indices}")

            results = []
            for idx in top_indices:
                similarity_score = similarities[idx]
                print(f"🔍 DEBUG: Chunk {idx} similarity: {similarity_score:.3f}")
                # Much lower threshold for fake embeddings (they can have negative correlations)
                if similarity_score > -0.5:  # Very low threshold for fake embeddings
                    results.append((self._chunks[idx], similarity_score, 'semantic'))
                    print(f"🔍 DEBUG: Added chunk {idx} with similarity {similarity_score:.3f}")

            # If no results meet threshold, still return the best match
            if not results and len(similarities) > 0:
                best_idx = np.argmax(similarities)
                best_similarity = similarities[best_idx]
                results.append((self._chunks[best_idx], best_similarity, 'semantic'))
                print(f"🔍 Using best match with similarity {best_similarity:.3f} (below threshold)")

            print(f"🔍 DEBUG: Semantic search returning {len(results)} results")
            self._performance_stats['semantic_searches'] += 1
            return results

        except Exception as e:
            print(f"⚠️ Semantic search failed: {e}")
            import traceback
            traceback.print_exc()
            return []
    
    def _keyword_search(self, query: str, top_k: int = 8) -> List[tuple]:
        """Perform keyword search using TF-IDF."""
        try:
            if not self._tfidf_vectorizer or self._tfidf_matrix is None:
                return []
            
            # Transform query to TF-IDF space
            query_vector = self._tfidf_vectorizer.transform([query])
            
            # Calculate TF-IDF similarities
            tfidf_similarities = cosine_similarity(query_vector, self._tfidf_matrix)[0]
            
            # Get top results with scores
            top_indices = np.argsort(tfidf_similarities)[-top_k:][::-1]
            
            results = []
            for idx in top_indices:
                if tfidf_similarities[idx] > 0.1:  # Threshold for keyword relevance
                    results.append((self._chunks[idx], tfidf_similarities[idx], 'keyword'))
            
            self._performance_stats['keyword_searches'] += 1
            return results
            
        except Exception as e:
            print(f"⚠️ Keyword search failed: {e}")
            return []
    
    def _combine_search_results(self, semantic_results: List[tuple], keyword_results: List[tuple], query: str) -> List[tuple]:
        """Combine semantic and keyword search results with intelligent weighting."""
        
        # Create a dictionary to merge results by document
        combined_scores = {}
        
        # Add semantic results (weight: 0.7)
        for doc, score, search_type in semantic_results:
            doc_id = id(doc)  # Use object id as unique identifier
            combined_scores[doc_id] = {
                'doc': doc,
                'semantic_score': score * 0.7,
                'keyword_score': 0.0,
                'combined_score': score * 0.7
            }
        
        # Add keyword results (weight: 0.3) and boost if already found semantically
        for doc, score, search_type in keyword_results:
            doc_id = id(doc)
            keyword_score = score * 0.3
            
            if doc_id in combined_scores:
                # Document found in both searches - boost its score
                combined_scores[doc_id]['keyword_score'] = keyword_score
                combined_scores[doc_id]['combined_score'] += keyword_score + 0.1  # Bonus for appearing in both
            else:
                # New document from keyword search
                combined_scores[doc_id] = {
                    'doc': doc,
                    'semantic_score': 0.0,
                    'keyword_score': keyword_score,
                    'combined_score': keyword_score
                }
        
        # Sort by combined score and return documents
        sorted_results = sorted(combined_scores.values(), key=lambda x: x['combined_score'], reverse=True)
        
        return [(item['doc'], item['combined_score'], 'hybrid') for item in sorted_results]
    
    def _apply_contract_boosting(self, results: List[tuple], query: str) -> List[Document]:
        """Apply contract-specific boosting to search results."""
        
        # Contract-specific keywords that should boost relevance
        contract_keywords = {
            'high': ['contract', 'agreement', 'terms', 'conditions', 'obligations', 'liability', 'breach'],
            'medium': ['party', 'parties', 'shall', 'hereby', 'whereas', 'therefore', 'provision'],
            'low': ['legal', 'law', 'court', 'dispute', 'jurisdiction', 'governing']
        }

        # Section reference boosting - very high priority for exact section matches
        
        query_lower = query.lower()
        reference_regexes = [_reference_regex(reference) for reference in extract_section_references(query)]
        boosted_results = []
        
        for doc, score, search_type in results:
            boost_factor = 1.0
            doc_content_lower = doc.page_content.lower()

            # Apply section reference boosting (highest priority)
            if any(re.search(regex, doc.page_content, re.IGNORECASE) for regex in reference_regexes):
                boost_factor += 0.5  # Very high boost for section matches

            # Apply keyword-based boosting
            for level, keywords in contract_keywords.items():
                for keyword in keywords:
                    if keyword in query_lower and keyword in doc_content_lower:
                        if level == 'high':
                            boost_factor += 0.2
                        elif level == 'medium':
                            boost_factor += 0.1
                        else:
                            boost_factor += 0.05
            
            # Boost if document contains numbers (often important in contracts)
            if re.search(r'\d+', query) and re.search(r'\d+', doc.page_content):
                boost_factor += 0.1
            
            # Apply boost
            final_score = score * boost_factor
            boosted_results.append((doc, final_score, search_type))
        
        # Sort by final score and return documents only
        boosted_results.sort(key=lambda x: x[1], reverse=True)
        return [doc for doc, score, search_type in boosted_results]

    def _exact_section_search(self, query: str, limit: int = 3) -> List[tuple]:
        """Find the sections the query names: headings first, then the rest of those sections, then mentions."""
        # The label added by ChunkDocuments can hold a title that looks like a heading
        texts = [re.sub(r'^\[Document: .*? \| Page: [^\]]*\] ', '', chunk.page_content) for chunk in self._chunks]
        sources = [chunk.metadata.get('source') for chunk in self._chunks]
        headings, continued, mentions = [], [], []

        # Enough to fill the limit even when each reference also has its bare form ("II.3")
        for reference in extract_section_references(query)[:2 * limit]:
            regex = _reference_regex(reference)
            form = next(p for p in SECTION_PATTERNS if re.fullmatch(p, reference, re.IGNORECASE))
            starts = [_heading_start(regex, text) for text in texts]
            # Only a document without a clear heading for this clause gets the looser rule
            titled = {source for source, start in zip(sources, starts) if start is not None}
            starts = [start if source in titled else _heading_start(regex, text, strict=False)
                      for text, source, start in zip(texts, sources, starts)]
            for i, (text, start) in enumerate(zip(texts, starts)):
                if start is None:
                    if re.search(regex, text, re.IGNORECASE):
                        mentions.append(i)
                    continue

                # The chunk overlap can repeat a heading and all that follows it in the next chunk
                if text[start:] in ''.join(texts[i + 1:i + 2]):
                    continue
                headings.append(i)

                rest = text[start + len(reference):]
                for j in range(i + 1, len(texts)):
                    if (len(continued) >= limit or not sources[i] or sources[j] != sources[i]
                            or _heading_start(form, rest) is not None):
                        break
                    rest = texts[j]
                    if re.search(r'\w', rest[:_heading_start(form, rest)]):
                        continued.append(j)

        ranked = list(dict.fromkeys(headings + continued + mentions))[:limit]
        # High score for exact matches
        return [(self._chunks[i], 2.0, 'exact-search') for i in ranked]

    def _update_avg_query_time(self, new_time: float) -> None:
        """Update running average of query times."""
        total_queries = self._performance_stats['total_queries']
        current_avg = self._performance_stats['avg_query_time']
        
        # Calculate new running average
        new_avg = ((current_avg * (total_queries - 1)) + new_time) / total_queries
        self._performance_stats['avg_query_time'] = new_avg
    
    def get_performance_stats(self) -> Dict[str, Any]:
        """Get retriever performance statistics."""
        return self._performance_stats.copy()

class Retriever:
    def __init__(self, documents, embedding, persist_directory):
        self.documents = documents
        self.embedding = embedding
        self.persist_directory = persist_directory
        self._use_chromadb = False  # its "contract_documents" collection is shared by all sessions and skips hybrid and clause search
        
    def get_retriever(self):
        try:
            print(f"🚨🚨🚨 RETRIEVER CREATION STARTED 🚨🚨🚨")
            print(f"🚨 DEBUG: Documents: {len(self.documents) if self.documents else 0}")

            if not self.documents:
                print("🚨 No documents provided to retriever")
                return None

            print(f"🚨 Processing {len(self.documents)} documents")

            # Try ChromaDB first for better performance and persistence
            if self._use_chromadb:
                print(f"🚨 Attempting to create ChromaDB retriever...")
                chromadb_retriever = self._create_chromadb_retriever()
                if chromadb_retriever:
                    print("🚨✓ Using ChromaDB-based retriever with connection pooling")
                    return chromadb_retriever
                else:
                    print("🚨⚠️ ChromaDB failed, falling back to in-memory retriever")

            # Fallback to simple in-memory retriever
            print(f"🚨 Creating SimpleRetriever with debug capabilities...")
            retriever = SimpleRetriever(self.documents, self.embedding)
            print("🚨✓ Using in-memory SimpleRetriever with debug logging")
            return retriever

        except Exception as e:
            print(f"🚨 Error creating retriever: {e}")
            import traceback
            traceback.print_exc()
            return None
    
    def _create_chromadb_retriever(self):
        """Create ChromaDB-based retriever with connection pooling."""
        try:
            from vector_store import VectorStore
            
            # Create enhanced vector store with pooling
            vector_store = VectorStore(
                documents=self.documents,
                embedding=self.embedding,
                persist_directory=self.persist_directory
            )
            
            # Create the ChromaDB vector store
            chromadb_store = vector_store.create_vector_store(
                collection_name="contract_documents"
            )
            
            if not chromadb_store:
                return None
            
            # Optimize the collection for better performance
            vector_store.optimize_collection()
            
            # Create ChromaDB-enhanced retriever
            chromadb_retriever = ChromaDBEnhancedRetriever(
                vector_store=chromadb_store,
                vector_store_wrapper=vector_store,
                fallback_retriever=SimpleRetriever(self.documents, self.embedding)
            )
            
            return chromadb_retriever
            
        except ImportError as e:
            print(f"⚠️ ChromaDB dependencies not available: {e}")
            return None
        except Exception as e:
            print(f"⚠️ ChromaDB retriever creation failed: {e}")
            import traceback
            traceback.print_exc()
            return None


class ChromaDBEnhancedRetriever(BaseRetriever):
    """Enhanced retriever using ChromaDB with fallback to in-memory search."""
    
    def __init__(self, vector_store, vector_store_wrapper, fallback_retriever):
        super().__init__()
        object.__setattr__(self, 'vector_store', vector_store)
        object.__setattr__(self, 'vector_store_wrapper', vector_store_wrapper)
        object.__setattr__(self, 'fallback_retriever', fallback_retriever)
        object.__setattr__(self, '_query_cache', {})
        object.__setattr__(self, '_performance_stats', {
            'chromadb_queries': 0,
            'fallback_queries': 0,
            'cache_hits': 0,
            'avg_query_time': 0,
            'total_queries': 0
        })
    
    def get_relevant_documents(self, query: str) -> List[Document]:
        """Public method for LangChain compatibility."""
        return self._get_relevant_documents(query)

    def _get_relevant_documents(self, query: str, *, run_manager = None) -> List[Document]:
        """Get relevant documents using ChromaDB with fallback."""
        query_start = time.time()
        self._performance_stats['total_queries'] += 1

        # Check cache first
        cache_key = f"chromadb_{query}"
        if cache_key in self._query_cache:
            self._performance_stats['cache_hits'] += 1
            print("✓ Query result loaded from cache")
            return self._query_cache[cache_key]

        try:
            # Try ChromaDB search first
            results = self.vector_store_wrapper.similarity_search_with_stats(query, k=4)

            if results:
                self._performance_stats['chromadb_queries'] += 1
                self._query_cache[cache_key] = results

                query_time = time.time() - query_start
                self._update_avg_query_time(query_time)

                print(f"✓ ChromaDB search completed in {query_time:.3f}s")
                return results
            else:
                print("⚠️ ChromaDB returned no results, trying fallback")

        except Exception as e:
            print(f"⚠️ ChromaDB search failed: {e}, using fallback")

        # Fallback to in-memory retriever
        try:
            fallback_results = self.fallback_retriever._get_relevant_documents(query)
            self._performance_stats['fallback_queries'] += 1

            # Cache fallback results too
            self._query_cache[cache_key] = fallback_results

            query_time = time.time() - query_start
            self._update_avg_query_time(query_time)

            print(f"✓ Fallback search completed in {query_time:.3f}s")
            return fallback_results

        except Exception as e:
            print(f"❌ Both ChromaDB and fallback searches failed: {e}")
            return []
    
    def _update_avg_query_time(self, new_time: float):
        """Update running average of query times."""
        total_queries = self._performance_stats['total_queries']
        current_avg = self._performance_stats['avg_query_time']
        
        new_avg = ((current_avg * (total_queries - 1)) + new_time) / total_queries
        self._performance_stats['avg_query_time'] = new_avg
    
    def get_performance_stats(self) -> Dict[str, Any]:
        """Get combined performance statistics."""
        stats = self._performance_stats.copy()
        
        # Add vector store stats if available
        if hasattr(self.vector_store_wrapper, 'get_performance_stats'):
            chromadb_stats = self.vector_store_wrapper.get_performance_stats()
            stats['chromadb_stats'] = chromadb_stats
        
        # Add fallback stats if available  
        if hasattr(self.fallback_retriever, 'get_performance_stats'):
            fallback_stats = self.fallback_retriever.get_performance_stats()
            stats['fallback_stats'] = fallback_stats
        
        return stats
