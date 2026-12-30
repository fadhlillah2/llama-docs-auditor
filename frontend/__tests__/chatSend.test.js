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
})
