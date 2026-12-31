import { render, screen, fireEvent, act } from '@testing-library/react'
import Chat from '../src/components/Chat'
import ApiService from '../src/services/api'

jest.mock('axios', () => ({
  __esModule: true,
  default: { create: () => ({ interceptors: { request: { use: jest.fn() }, response: { use: jest.fn() } } }) },
}))
jest.mock('../src/components/Message', () => ({ message, position }) => <p data-testid={position}>{message}</p>)
jest.mock('../src/components/MobileChat', () => () => null)

const welcome = 'Ask me any question about your document?'
const lease = { id: '1', fileName: 'lease.txt', sessionId: '5537a9e0...' }
const nda = { id: '2', fileName: 'nda.txt', sessionId: '81c2f04d...' }

const bubbles = () => screen.queryAllByTestId(/_bubble$/).map((bubble) => bubble.textContent)
const waiting = () => screen.queryByText(/^Processing with Groq/) !== null
const setDocuments = (...documents) => {
  localStorage.setItem('uploadedDocuments', JSON.stringify(documents))
  act(() => { window.dispatchEvent(new Event('storage')) })
}
const upload = (...documents) => {
  setDocuments(...documents)
  ApiService.setCurrentSessionId(documents[documents.length - 1].sessionId)
}

describe('A conversation', () => {
  let askQuestion

  // Sends a question and returns the functions that finish its request
  const ask = (question) => {
    let request
    askQuestion.mockReturnValueOnce(new Promise((resolve, reject) => { request = { resolve, reject } }))
    fireEvent.change(screen.getByLabelText('Chat input'), { target: { value: question } })
    fireEvent.click(screen.getByLabelText('Send message'))
    return {
      answer: (result) => act(async () => request.resolve({ data: { result } })),
      fail: (error) => act(async () => request.reject({ response: { data: { error } } })),
    }
  }

  beforeEach(() => {
    localStorage.clear()
    Element.prototype.scrollTo = jest.fn()
    askQuestion = jest.spyOn(ApiService, 'askQuestion')
    jest.spyOn(console, 'log').mockImplementation(() => {})
    jest.spyOn(console, 'error').mockImplementation(() => {})
    jest.spyOn(window, 'confirm').mockReturnValue(true)
    upload(lease)
  })

  afterEach(() => {
    jest.useRealTimers()
    jest.restoreAllMocks()
  })

  describe('started while an answer is awaited', () => {
    test('stops waiting and ignores the old answer', async () => {
      render(<Chat />)
      const old = ask('q1')
      fireEvent.click(screen.getByText('New Chat'))
      expect(waiting()).toBe(false)
      await old.answer('a1')
      expect(bubbles()).toEqual([welcome])
    })

    test('ignores the old error', async () => {
      render(<Chat />)
      const old = ask('q1')
      fireEvent.click(screen.getByText('New Chat'))
      await old.fail('The language model did not answer.')
      expect(bubbles()).toEqual([welcome])
      expect(screen.queryByText('The language model did not answer.')).toBeNull()
    })

    test('keeps the cleared history cleared', async () => {
      render(<Chat />)
      await ask('q1').answer('a1')
      const old = ask('q2')
      expect(localStorage.getItem('conversationHistory')).toContain('q2')
      fireEvent.click(screen.getByText('Clear History'))
      await old.answer('a2')
      expect(bubbles()).toEqual([welcome])
      expect(localStorage.getItem('conversationHistory')).toBeNull()
    })

    test('takes a new question that the old answer does not touch', async () => {
      render(<Chat />)
      const old = ask('q1')
      fireEvent.click(screen.getByText('New Chat'))
      const next = ask('q2')
      await old.answer('a1')
      expect(bubbles()).toEqual([welcome, 'q2'])
      expect(waiting()).toBe(true)
      await next.answer('a2')
      expect(bubbles()).toEqual([welcome, 'q2', 'a2'])
      expect(waiting()).toBe(false)
    })
  })

  describe('that goes on after a second upload', () => {
    test('moves to the new session and is back after a reload', async () => {
      const page = render(<Chat />)
      await ask('q1').answer('a1')
      upload(lease, nda)
      await ask('q2').answer('a2')
      expect(screen.getByText(/Session: 81c2f04d/)).toBeInTheDocument()
      expect(Object.keys(JSON.parse(localStorage.getItem('conversationHistory')))).toEqual(['81c2f04d...'])
      page.unmount()
      render(<Chat />)
      expect(bubbles()).toEqual(['q1', 'a1', 'q2', 'a2'])
    })

    test('is back after a reload when the question failed', async () => {
      const page = render(<Chat />)
      await ask('q1').answer('a1')
      upload(lease, nda)
      await ask('q2').fail('The language model did not answer.')
      page.unmount()
      render(<Chat />)
      expect(bubbles()).toEqual(['q1', 'a1', 'q2'])
    })
  })

  describe('after a reload', () => {
    const reload = (page) => {
      page.unmount()
      return render(<Chat />)
    }

    test('stays empty when New Chat was pressed', async () => {
      const page = render(<Chat />)
      await ask('q1').answer('a1')
      fireEvent.click(screen.getByText('New Chat'))
      reload(page)
      expect(bubbles()).toEqual([])
    })

    test('has only the questions asked since New Chat', async () => {
      const page = render(<Chat />)
      await ask('q1').answer('a1')
      upload(lease, nda)
      fireEvent.click(screen.getByText('New Chat'))
      await ask('q2').answer('a2')
      reload(page)
      expect(bubbles()).toEqual([welcome, 'q2', 'a2'])
    })

    test('has the question asked after the newest document was deleted', async () => {
      upload(lease, nda)
      const page = render(<Chat />)
      await ask('q1').answer('a1')
      setDocuments(lease)
      await ask('q2').answer('a2')
      reload(page)
      expect(bubbles()).toEqual(['q1', 'a1', 'q2', 'a2'])
    })

    test('has the newest of several conversations saved earlier', () => {
      const saved = (sessionId, message) => ({ sessionId, messages: [{ position: 'right_bubble', message }] })
      localStorage.setItem('conversationHistory', JSON.stringify({
        '5537a9e0...': saved('5537a9e0...', 'q1'),
        '81c2f04d...': saved('81c2f04d...', 'q2'),
      }))
      render(<Chat />)
      expect(bubbles()).toEqual(['q2'])
      expect(screen.getByText(/Session: 81c2f04d/)).toBeInTheDocument()
    })

    test.each(['{', 'null', '{}', '[]', '"text"', '{"5537a9e0...":null}', '{"5537a9e0...":{}}'])(
      'is empty when the saved data is %s', (data) => {
        localStorage.setItem('conversationHistory', data)
        render(<Chat />)
        expect(bubbles()).toEqual([])
      }
    )
  })

  describe('waiting for an answer', () => {
    beforeEach(() => jest.useFakeTimers())

    const pass = (ms) => act(() => { jest.advanceTimersByTime(ms) })

    test('shows each stage at its time', () => {
      render(<Chat />)
      ask('q1')
      expect(screen.getByText('Understanding your question...')).toBeInTheDocument()
      for (const [ms, message, progress] of [
        [500, 'Analyzing your query...', '25%'],
        [500, 'Searching through documents...', '50%'],
        [1000, 'Generating AI response...', '75%'],
        [1000, 'Finalizing answer...', '90%'],
      ]) {
        pass(ms)
        expect(screen.getByText(message)).toBeInTheDocument()
        expect(screen.getByText(progress)).toBeInTheDocument()
      }
    })

    test('follows the stages of the latest question only', () => {
      render(<Chat />)
      ask('q1')
      pass(400)
      fireEvent.click(screen.getByText('New Chat'))
      ask('q2')
      pass(400)
      expect(screen.getByText('Understanding your question...')).toBeInTheDocument()
      pass(100)
      expect(screen.getByText('Analyzing your query...')).toBeInTheDocument()
    })
  })

  describe('quick questions', () => {
    const quickQuestions = () => {
      fireEvent.focus(screen.getByLabelText('Chat input'))
      return [...document.querySelectorAll('.suggestion-item')].map((item) => item.textContent)
    }

    test('add the ones for the document to the first five general ones', () => {
      upload(nda)
      render(<Chat />)
      expect(quickQuestions()).toEqual([
        'What information is considered confidential?',
        'How long does confidentiality last?',
        'What are the penalties for breach?',
        'What are the payment terms?',
        'When can this contract be terminated?',
        'What are the obligations of each party?',
        'Are there any liability limitations?',
        'What is the governing law?',
      ])
    })

    test('are the general ones again once the document is removed', () => {
      render(<Chat />)
      const general = quickQuestions()
      expect(general).toHaveLength(8)
      setDocuments(nda)
      expect(quickQuestions()).not.toEqual(general)
      setDocuments()
      expect(quickQuestions()).toEqual(general)
    })
  })
})
