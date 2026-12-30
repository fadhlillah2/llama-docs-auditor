import axios from 'axios'
import ApiService from '../src/services/api'

jest.mock('axios', () => {
  const instance = {
    post: jest.fn(),
    interceptors: { request: { use: jest.fn() }, response: { use: jest.fn() } },
  }
  return { __esModule: true, default: { create: () => instance } }
})

const sessionId = '5537a9e0...'
const user = (message) => ({ position: 'right_bubble', message, sessionId })
const assistant = (message) => ({ position: 'left_bubble', message, sessionId })

const sentHistory = (messages) => {
  const { post } = axios.create()
  post.mockClear()
  ApiService.askQuestion('And the deposit?', messages)
  expect(post).toHaveBeenCalledWith('/ask_ai', {
    prompt: 'And the deposit?',
    chat_history: expect.any(Array),
  })
  return post.mock.calls[0][1].chat_history
}

describe('Chat history sent with a question', () => {
  beforeEach(() => ApiService.setCurrentSessionId(sessionId))

  test('is empty without earlier messages', () => {
    expect(sentHistory()).toEqual([])
  })

  test('maps the bubbles to human and ai turns', () => {
    expect(sentHistory([user('What is the rent?'), assistant('500 per month')])).toEqual([
      { type: 'human', content: 'What is the rent?' },
      { type: 'ai', content: '500 per month' },
    ])
  })

  test('keeps the last four turns after dropping the welcome message and the unanswered question', () => {
    const history = sentHistory([
      { ...assistant('Ask me any question about your document?'), id: 'welcome-message', sessionId: undefined },
      user('q1'),
      assistant('a1'),
      user('q2'),
      assistant('a2'),
      user('q3'),
      { ...assistant('Document is still being processed.'), type: 'error' },
    ])
    expect(history.map((turn) => turn.content)).toEqual(['q1', 'a1', 'q2', 'a2'])
  })

  test('leaves out a question that failed and is asked again', () => {
    const history = sentHistory([user('q1'), assistant('a1'), user('And the deposit?')])
    expect(history.map((turn) => turn.content)).toEqual(['q1', 'a1'])
  })

  test('leaves out messages about an earlier upload', () => {
    const messages = [user('What is the rent?'), assistant('500 per month')]
    ApiService.setCurrentSessionId('81c2f04d...')
    expect(sentHistory(messages)).toEqual([])
  })

  test('leaves out saved messages without a session', () => {
    localStorage.clear()
    expect(sentHistory([{ ...user('q1'), sessionId: undefined }, { ...assistant('a1'), sessionId: undefined }])).toEqual([])
  })
})
