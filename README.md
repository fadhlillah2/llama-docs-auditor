# llama-docs-auditor

Ask questions about a contract in Indonesian or English. Upload a PDF, a DOCX or text file, or a photo of the document; the app extracts the text, finds the relevant passages and has a Llama model answer from them.

It was a Top 50 entry at the Meta Llama Hackathon 2025 (Hacktiv8 Indonesia). It started from [eyaya/High-Precision-Contract-Advisor-RAG](https://github.com/eyaya/High-Precision-Contract-Advisor-RAG); image OCR, hybrid search, sessions and the move from OpenAI to Groq were added here.

## Stack

- Backend: Flask, LangChain, ChromaDB, scikit-learn
- Model: `llama-3.3-70b-versatile` on Groq
- OCR: EasyOCR, with Tesseract as fallback
- Frontend: Next.js 14, TypeScript, Tailwind CSS

The retrieved contract text is sent to the Groq API with every question.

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

The API works from the command line. Wait until `/status` says `ready` before asking:

```bash
curl -c jar -F file=@backend/uploads/demo_contract.txt http://127.0.0.1:8081/upload_file
curl -b jar http://127.0.0.1:8081/status
curl -b jar -H 'Content-Type: application/json' \
  -d '{"prompt": "What are the payment terms?"}' http://127.0.0.1:8081/ask_ai
```

## How it works

1. The upload is checked, then indexed in a background thread. A session holds one document and expires after 30 minutes without use.
2. Images go through EasyOCR, then Tesseract (if installed) when EasyOCR finds too little text.
3. The text is split into chunks of 1200 characters with an overlap of 200.
4. Search combines embedding similarity with TF-IDF and boosts contract terms. If the question names a clause such as "Section II.3" and no result contains a reference of that form, the chunks are searched for that exact reference.
5. The top results, cut to 4000 characters, go to the model with the question. An API request can include earlier messages in `chat_history`; the last four are used.

The code is in `rag/` (extraction and search), `test_simple_direct_qa.py` (prompt and model call), `backend/server.py` (routes) and `frontend/src/`.

## Tests

```bash
python -m unittest tests.test_section_references
```

These cover the clause lookup and need no API key. `backend/test_server.py`, `backend/test_rag_pipeline.py` and `frontend/__tests__/` are out of date. [docs/EVALUATION_USAGE.md](docs/EVALUATION_USAGE.md) explains what the saved evaluation reports do and do not measure.

## Known problems

- Uploading from the web app does not finish, because the frontend does not send the session cookie. The curl commands above work around it.
- The embedding half of the search does not reflect the question: the query is passed as a string where the embedding function expects a list. TF-IDF and the clause lookup do the useful ranking.
- The text cleanup before indexing splits some ordinary words, for example "information" into "infor mation".
- After the first document the server processes, the EasyOCR cleanup turns every "l" into "1" and every "S" into "5", which damages ordinary words.
- If all OCR methods fail, a built-in contract template is indexed instead of returning an error.
- The risk and compliance scores on the analytics screen are placeholders.
- `/upload_batch` fails because of a missing import.
