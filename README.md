# llama-docs-auditor

Ask questions about a contract in Indonesian or English. Upload a PDF, a DOCX or text file, or a photo of the document; the app extracts the text, finds the relevant passages and has a Llama model answer from them.

It was a Top 50 entry at the Meta Llama Hackathon 2025 (Hacktiv8 Indonesia). It started from [eyaya/High-Precision-Contract-Advisor-RAG](https://github.com/eyaya/High-Precision-Contract-Advisor-RAG); image OCR, hybrid search, sessions and the move from OpenAI to Groq were added here.

## Stack

- Backend: Flask, LangChain, scikit-learn, and the default embedding function from ChromaDB
- Model: `llama-3.3-70b-versatile` on Groq
- OCR: EasyOCR, with Tesseract as fallback
- Frontend: Next.js 14, TypeScript, Tailwind CSS

The retrieved contract text and up to four earlier chat messages are sent to the Groq API with every question.

## Running it

You need Python 3.10, Node.js 18.17 or later and a [Groq API key](https://console.groq.com/keys).

```bash
echo "GROQ_API_KEY=your-key" > .env

python3.10 -m venv .venv
source .venv/bin/activate
pip install -r requirements-python310.txt Flask-Session docx2txt

(cd frontend && npm install --ignore-scripts)
```

`Flask-Session` and `docx2txt` are missing from the requirements files, and the husky install script fails inside `frontend/`, so use these commands instead of `setup-project.sh`.

Start the two services in separate terminals:

```bash
# API on http://127.0.0.1:8081
source .venv/bin/activate && cd backend && python server.py

# Web app on http://localhost:3000
cd frontend && npm run dev
```

The API can also be used from the command line. Wait until `/status` says `ready` before asking:

```bash
curl -c jar -F file=@backend/uploads/demo_contract.txt http://127.0.0.1:8081/upload_file
curl -b jar http://127.0.0.1:8081/status
curl -b jar -H 'Content-Type: application/json' \
  -d '{"prompt": "What are the payment terms?"}' http://127.0.0.1:8081/ask_ai
```

## How it works

1. The upload is checked, then indexed. A single document is indexed in a background thread, a batch before the upload request returns. A session holds one upload, either a single document or a batch (16 MB per upload in both cases), and expires after 30 minutes without use. The uploaded files are deleted from the server within about 10 minutes after the session expires. Sessions are kept in memory, so files left behind when the server stops have to be deleted by hand from the upload folder (`data/uploads/`, or `SECURE_UPLOAD_DIR` in production).
2. Images go through EasyOCR, then Tesseract (if installed) when EasyOCR finds too little text. If no text can be read, the upload is reported as failed.
3. The text is split into chunks of 1200 characters with an overlap of 200.
4. Search combines embedding similarity with TF-IDF and boosts contract terms. If the question names a clause such as "Section II.3" or "Pasal 5", up to three chunks go to the top of the results: first the one where that clause seems to start, judging by the words around the reference, then the chunks it continues in, then chunks that only mention it.
5. The top results, cut to 4000 characters, go to the model with the question and the last four chat messages. The web app sends those messages itself; an API request can include them in `chat_history`.

The code is in `rag/` (extraction and search), `test_simple_direct_qa.py` (prompt and model call), `backend/server.py` (routes) and `frontend/src/`.

## Tests

```bash
python -m unittest tests.test_section_references tests.test_text_and_search tests.test_upload_flow
```

These cover the clause lookup, the text cleanup, the search and the upload routes. They use stand-ins for the model, embeddings and OCR, so they need no API key. `backend/test_server.py`, `backend/test_rag_pipeline.py` and `frontend/__tests__/Upload.test.js` are out of date. Run `npx jest chatHistory chatSend multiUpload` in `frontend/` to check how the web app sends questions, the chat history and several files at once. [docs/EVALUATION_USAGE.md](docs/EVALUATION_USAGE.md) explains what the saved evaluation reports do and do not measure.
