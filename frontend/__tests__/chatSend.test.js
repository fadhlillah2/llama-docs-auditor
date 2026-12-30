import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import Chat from '../src/components/Chat'
import ApiService from '../src/services/api'

jest.mock('axios', () => ({
  __esModule: true,
  default: { create: () => ({ interceptors: { request: { use: jest.fn() }, response: { use: jest.fn() } } }) },
}))
jest.mock('../src/components/Message', () => ({ message, position }) => <p data-testid={position}>{message}</p>)
jest.mock('../src/components/MobileChat', () => ({ onSendMessage }) => (
  <button onClick={() => onSendMessage('Asked on a phone')}>mobile send</button>
))

const answer = (result) => ({ data: { result, session_id: '5537a9e0...' } })
const failure = { message: 'Request failed', response: { data: { error: 'The language model did not answer.' } } }
const bubbles = (position) => screen.queryAllByTestId(position).map((bubble) => bubble.textContent)

describe('Sending a question', () => {
  let askQuestion

  beforeEach(() => {
    Element.prototype.scrollTo = jest.fn()
    askQuestion = jest.spyOn(ApiService, 'askQuestion').mockResolvedValue(answer('In 30 days'))
    jest.spyOn(console, 'error').mockImplementation(() => {})
    render(<Chat />)
  })

  afterEach(() => jest.restoreAllMocks())

  test('a suggestion is sent when clicked', async () => {
    fireEvent.click(screen.getAllByText('What are the payment terms?')[0])
    await waitFor(() => expect(bubbles('left_bubble')).toEqual(['In 30 days']))
    expect(askQuestion).toHaveBeenCalledWith('What are the payment terms?', [])
    expect(bubbles('right_bubble')).toEqual(['What are the payment terms?'])
  })

  test('the mobile chat sends its own text', async () => {
    fireEvent.click(screen.getByText('mobile send'))
    await waitFor(() => expect(askQuestion).toHaveBeenCalledWith('Asked on a phone', []))
    await waitFor(() => expect(bubbles('left_bubble')).toEqual(['In 30 days']))
  })

  test('the send button sends the typed text', async () => {
    fireEvent.change(screen.getByLabelText('Chat input'), { target: { value: 'Typed question' } })
    fireEvent.click(screen.getByLabelText('Send message'))
    await waitFor(() => expect(bubbles('left_bubble')).toEqual(['In 30 days']))
    expect(askQuestion).toHaveBeenCalledWith('Typed question', [])
  })

  test('Try Again repeats the failed question once', async () => {
    askQuestion.mockRejectedValueOnce(failure)
    fireEvent.change(screen.getByLabelText('Chat input'), { target: { value: 'And the deposit?' } })
    fireEvent.click(screen.getByLabelText('Send message'))

    fireEvent.click(await screen.findByText('Try Again'))
    await waitFor(() => expect(bubbles('left_bubble')).toEqual(['In 30 days']))
    expect(askQuestion).toHaveBeenLastCalledWith('And the deposit?', [])
    expect(bubbles('right_bubble')).toEqual(['And the deposit?'])
    expect(screen.queryByText('Try Again')).toBeNull()
  })

  test('a reply without an answer is an error that can be tried again', async () => {
    askQuestion.mockResolvedValueOnce({ data: { error: 'Document is still being processed.' } })
    fireEvent.click(screen.getAllByText('What are the payment terms?')[0])
    fireEvent.click(await screen.findByText('Try Again'))
    await waitFor(() => expect(bubbles('left_bubble')).toEqual(['In 30 days']))
    expect(bubbles('right_bubble')).toEqual(['What are the payment terms?'])
  })

  test('an unreachable server shows the connection error until a retry works', async () => {
    askQuestion.mockRejectedValueOnce({ message: 'Network Error', code: 'ERR_NETWORK' })
    fireEvent.click(screen.getAllByText('What are the payment terms?')[0])
    fireEvent.click(await screen.findByText('Retry Connection'))
    await waitFor(() => expect(bubbles('left_bubble')).toEqual(['In 30 days']))
    expect(screen.getByText('Online')).toBeInTheDocument()
  })

  test('a server failure is shown as an error and not as an answer', async () => {
    askQuestion.mockRejectedValueOnce(failure)
    fireEvent.change(screen.getByLabelText('Chat input'), { target: { value: 'And the deposit?' } })
    fireEvent.click(screen.getByLabelText('Send message'))
    expect(await screen.findByText('The language model did not answer.')).toBeInTheDocument()
    expect(bubbles('left_bubble')).toEqual([])
  })

  describe('with the focus in the question box', () => {
    const input = () => screen.getByLabelText('Chat input')
    const type = (value) => fireEvent.change(input(), { target: { value } })
    const enter = () => fireEvent.keyPress(input(), { key: 'Enter', charCode: 13 })
    // jsdom does not move the focus on a click, so check that the press is told not to
    const press = (element) => {
      expect(fireEvent.mouseDown(element)).toBe(false)
      fireEvent.click(element)
    }

    let reply
    beforeEach(() => {
      askQuestion.mockReturnValueOnce(new Promise((resolve, reject) => { reply = { resolve, reject } }))
      input().focus()
    })

    test.each([
      ['Enter', () => { type('q1'); enter() }],
      ['the send button', () => { type('q1'); press(screen.getByLabelText('Send message')) }],
      ['a suggestion', () => press(screen.getAllByText('What are the payment terms?')[0])],
      ['a quick question', () => press(screen.getAllByText('What are the payment terms?')[1])],
    ])('%s keeps the focus and what is typed before the answer', async (_, send) => {
      send()
      expect(input()).toBeEnabled()
      type('next')
      reply.resolve(answer('In 30 days'))
      await waitFor(() => expect(bubbles('left_bubble')).toEqual(['In 30 days']))
      expect(input()).toHaveFocus()
      expect(input()).toHaveValue('next')
    })

    test('what is typed survives an error and Try Again', async () => {
      type('q1')
      enter()
      expect(input()).toBeEnabled()
      type('next')
      reply.reject(failure)
      const retry = await screen.findByText('Try Again')
      expect(input()).toHaveFocus()
      expect(input()).toHaveValue('next')
      fireEvent.click(retry)
      await waitFor(() => expect(bubbles('left_bubble')).toEqual(['In 30 days']))
      expect(input()).toHaveValue('next')
    })

    test('a second question waits for the first answer', async () => {
      type('q1')
      enter()
      type('q2')
      enter()
      press(screen.getByLabelText('Send message'))
      expect(askQuestion).toHaveBeenCalledTimes(1)
      reply.resolve(answer('In 30 days'))
      await waitFor(() => expect(bubbles('left_bubble')).toEqual(['In 30 days']))
      expect(bubbles('right_bubble')).toEqual(['q1'])
    })
  })
})
