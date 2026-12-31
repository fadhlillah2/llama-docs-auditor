import { render, screen, fireEvent, waitFor, act } from '@testing-library/react'
import axios from 'axios'
import Swal from 'sweetalert2'
import Upload from '../src/components/Upload'
import ApiService from '../src/services/api'

jest.mock('axios', () => {
  const instance = {
    get: jest.fn(),
    post: jest.fn(),
    interceptors: { request: { use: jest.fn() }, response: { use: jest.fn() } },
  }
  return { __esModule: true, default: { create: () => instance } }
})
jest.mock('sweetalert2', () => ({ fire: jest.fn() }))

const { get, post, interceptors } = axios.create()
const onResponse = interceptors.response.use.mock.calls[0][0]

const text = (name) => new File(['Rent is 500 per month.'], name, { type: 'text/plain' })
const before = [{ id: '1', fileName: 'first.txt', sessionId: '5537a9e0...' }]
const processing = { data: { status: 'processing', message: 'Still processing document...' } }
const uploaded = {
  status: 'success',
  message: 'ok',
  session_id: '81c2f04d...',
  file_info: [{ filename: 'lease.txt', size: 22, type: 'txt' }, { filename: 'nda.txt', size: 22, type: 'txt' }],
  batch_results: {
    total_files: 2,
    files_processed: 2,
    failed_files: [],
    processing_time: 1,
    processing_results: { 'lease.txt': { success: true }, 'nda.txt': { success: true } },
  },
}

// Like axios: an aborted request fails, and the interceptor sees the response of the others
const hold = (mock) => {
  let finish
  mock.mockImplementationOnce((...args) => new Promise((resolve, reject) => {
    const config = args[args.length - 1]
    finish = (data) => { if (!config.signal?.aborted) resolve(onResponse({ data, config })) }
    config.signal?.addEventListener('abort', () => reject(new Error('canceled')))
  }))
  return (data) => act(async () => finish(data))
}

const choose = async (files) => {
  fireEvent.change(document.querySelector('input[type="file"]'), { target: { files } })
  await screen.findByText(`Selected Documents (${files.length})`)
}
const send = async () => {
  fireEvent.submit(document.querySelector('form'))
  await screen.findByRole('button', { name: 'Cancel upload' })
}
const cancel = () => fireEvent.click(screen.getByRole('button', { name: 'Cancel upload' }))
const documents = () => JSON.parse(localStorage.getItem('uploadedDocuments'))
const cancelled = () => post.mock.calls.filter(([url]) => url === '/cancel_upload').map(([, body]) => body)
const sentId = (call) => post.mock.calls[call][1].get('upload_id')

const expectCancelled = (files) => {
  expect(screen.queryByRole('button', { name: 'Cancel upload' })).toBeNull()
  expect(screen.getByText('Upload cancelled.')).toBeInTheDocument()
  expect(screen.getByText(`Selected Documents (${files.length})`)).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Upload and analyze documents' })).toBeEnabled()
  expect(Swal.fire).not.toHaveBeenCalled()
  expect(documents()).toEqual(before)
  expect(localStorage.getItem('batch_results')).toBeNull()
  expect(localStorage.getItem('rag_session_id')).toBe('5537a9e0...')
  expect(sentId(0)).toMatch(/^.{16,64}$/)
  expect(cancelled()).toEqual([{ upload_id: sentId(0) }])
}

describe.each([
  ['one file', [text('lease.txt')]],
  ['several files', [text('lease.txt'), text('nda.txt')]],
])('Cancelling the upload of %s', (_, files) => {
  beforeEach(() => {
    get.mockReset()
    post.mockReset()
    Swal.fire.mockClear()
    jest.spyOn(console, 'error').mockImplementation(() => {})
    localStorage.clear()
    localStorage.setItem('uploadedDocuments', JSON.stringify(before))
    localStorage.setItem('rag_session_id', '5537a9e0...')
    post.mockResolvedValue({ data: { status: 'success' } })
    render(<Upload />)
  })

  afterEach(() => {
    jest.useRealTimers()
    jest.restoreAllMocks()
  })

  test('works while the files are sent', async () => {
    const finishUpload = hold(post)
    await choose(files)
    await send()
    cancel()
    expectCancelled(files) // at once, so a next upload is safe
    await finishUpload(uploaded)
    expectCancelled(files)
    expect(get).not.toHaveBeenCalled()
  })

  test('works after the progress box has closed by itself', async () => {
    hold(post)
    await choose(files)
    jest.useFakeTimers()
    await send()
    act(() => { jest.advanceTimersByTime(120000) })
    expect(screen.queryByText('Overall Progress')).toBeNull()
    cancel()
    await act(async () => {})
    expectCancelled(files)
  })

  test.each(['before', 'after'])('keeps the session of an upload that finished %s it', async (moment) => {
    const finishUpload = hold(post)
    hold(get)
    await choose(files)
    await send()
    if (moment === 'after') await finishUpload(uploaded)
    ApiService.setCurrentSessionId('99999999...')
    if (moment === 'before') await finishUpload(uploaded)
    cancel()
    await act(async () => {})
    expect(localStorage.getItem('rag_session_id')).toBe('99999999...')
  })

  test('starts the progress of the next upload at zero', async () => {
    hold(post)
    await choose(files)
    jest.useFakeTimers()
    await send()
    act(() => { jest.advanceTimersByTime(5000) })
    expect(screen.queryByText('Time elapsed: 0s')).toBeNull()
    cancel()
    hold(post)
    await send()
    expect(screen.getByText('Time elapsed: 0s')).toBeInTheDocument()
  })

  test('works while the status is requested', async () => {
    const finishUpload = hold(post)
    hold(get)
    await choose(files)
    await send()
    await finishUpload(uploaded)
    expect(localStorage.getItem('rag_session_id')).toBe('81c2f04d...')
    cancel()
    await act(async () => {})
    expectCancelled(files)
  })

  test.each([
    ['the next status request', () => get.mockResolvedValue(processing)],
    ['a failed status request is repeated', () => get.mockRejectedValue(new Error('Network Error'))],
  ])('works before %s', async (_, prepare) => {
    prepare()
    const finishUpload = hold(post)
    await choose(files)
    await send()
    jest.useFakeTimers()
    await finishUpload(uploaded)
    expect(get).toHaveBeenCalledTimes(1)
    cancel()
    await act(() => jest.advanceTimersByTimeAsync(10000))
    expectCancelled(files)
    expect(get).toHaveBeenCalledTimes(1)
  })

  test('forgets the session of a first upload, also when the server is gone', async () => {
    localStorage.removeItem('rag_session_id')
    const finishUpload = hold(post)
    hold(get)
    await choose(files)
    await send()
    await finishUpload(uploaded)
    post.mockRejectedValue(new Error('Network Error'))
    cancel()
    await act(async () => {})
    expect(localStorage.getItem('rag_session_id')).toBeNull()
    expect(screen.getByText('Upload cancelled.')).toBeInTheDocument()
  })

  test('leaves the next upload alone', async () => {
    let finishOld
    post.mockReturnValueOnce(new Promise((resolve) => { finishOld = resolve })) // answers although it is cancelled
    get.mockResolvedValue({ data: { status: 'ready', message: 'QA system ready' } })
    await choose(files)
    await send()
    cancel()

    const finishNext = hold(post)
    await send()
    await act(async () => finishOld({ data: uploaded }))
    expect(screen.getByRole('button', { name: 'Cancel upload' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /^(Uploading|Processing) files$/ })).toBeDisabled()
    expect(documents()).toEqual(before)
    expect(Swal.fire).not.toHaveBeenCalled()

    await finishNext({ ...uploaded, session_id: '99999999...' })
    await waitFor(() => expect(Swal.fire).toHaveBeenCalledTimes(1))
    expect(documents().slice(1).map((doc) => doc.sessionId)).toEqual(files.map(() => '99999999...'))
    expect(cancelled()).toEqual([{ upload_id: sentId(0) }])
    expect(sentId(2)).not.toBe(sentId(0))
  })
})
