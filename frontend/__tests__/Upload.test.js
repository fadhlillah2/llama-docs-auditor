import { render, screen, fireEvent, waitFor, act } from '@testing-library/react'
import axios from 'axios'
import Swal from 'sweetalert2'
import Upload from '../src/components/Upload'

jest.mock('axios', () => {
  const instance = {
    get: jest.fn(),
    post: jest.fn(),
    interceptors: { request: { use: jest.fn() }, response: { use: jest.fn() } },
  }
  return { __esModule: true, default: { create: () => instance } }
})
jest.mock('sweetalert2', () => ({ fire: jest.fn() }))

const file = new File(['Rent is 500 per month.'], 'lease.txt', { type: 'text/plain' })

const upload = async () => {
  render(<Upload />)
  fireEvent.change(document.querySelector('input[type="file"]'), { target: { files: [file] } })
  await screen.findByText('Selected Documents (1)')
  const button = screen.getByRole('button', { name: 'Upload and analyze documents' })
  expect(button).toBeEnabled()
  fireEvent.click(button)
}

const expectToast = (toast) => waitFor(() => expect(Swal.fire).toHaveBeenCalledWith(expect.objectContaining(toast)))

describe('Uploading one file', () => {
  const { get, post } = axios.create()

  beforeEach(() => {
    jest.clearAllMocks()
    localStorage.clear()
    get.mockResolvedValue({ data: { status: 'ready', message: 'Ready', processing_complete: true } })
    post.mockResolvedValue({ data: { status: 'success', session_id: '5537a9e0...', message: 'ok' } })
  })

  afterEach(() => {
    jest.useRealTimers()
    jest.restoreAllMocks()
  })

  test('shows the page with the button off until a file is chosen', () => {
    render(<Upload />)
    expect(screen.getByRole('heading', { name: /Upload Your Documents/ })).toBeInTheDocument()
    expect(document.querySelector('input[type="file"]')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Upload and analyze documents' })).toBeDisabled()
  })

  test('sends the file once and lists the document', async () => {
    await upload()
    await expectToast({ title: 'File uploaded successfully!', icon: 'success' })
    expect(post).toHaveBeenCalledTimes(1)
    expect(post.mock.calls[0][0]).toBe('/upload_file')
    const sent = post.mock.calls[0][1].getAll('file')
    expect(sent).toHaveLength(1)
    expect(sent[0]).toBe(file) // toEqual treats any two files as equal
    expect(JSON.parse(localStorage.getItem('uploadedDocuments'))).toEqual([
      expect.objectContaining({ fileName: 'lease.txt', fileSize: 22, status: 'processed', sessionId: '5537a9e0...' }),
    ])
  })

  test('shows the upload is running and turns the button off', async () => {
    let finish
    post.mockReturnValue(new Promise((resolve) => { finish = resolve }))
    await upload()
    const name = /^(Uploading|Processing) files$/
    expect(await screen.findByRole('button', { name })).toBeDisabled()

    finish({ data: { status: 'success', session_id: '5537a9e0...', message: 'ok' } })
    await waitFor(() => expect(screen.queryByRole('button', { name })).not.toBeInTheDocument())
  })

  test.each([[390, 'top-right'], [768, 'top-right'], [1024, 'top']])(
    'shows the notification on a page %i wide at the %s', async (width, position) => {
      jest.replaceProperty(window, 'innerWidth', width)
      await upload()
      await expectToast({ title: 'File uploaded successfully!', toast: true, position })
    }
  )

  test('leaves nothing chosen after an upload', async () => {
    await upload()
    await expectToast({ title: 'File uploaded successfully!' })
    expect(await screen.findByRole('button', { name: 'Upload and analyze documents' })).toBeDisabled()
  })

  test('keeps a file that is chosen right after an upload', async () => {
    jest.useFakeTimers()
    await upload()
    await expectToast({ title: 'File uploaded successfully!' })
    const next = new File(['Rent is 700 per month.'], 'garage.txt', { type: 'text/plain' })
    fireEvent.change(document.querySelector('input[type="file"]'), { target: { files: [next] } })
    await screen.findByText('garage.txt')
    act(() => { jest.advanceTimersByTime(2500) })
    expect(screen.getByText('garage.txt')).toBeInTheDocument()
  })

  test('asks for a file when there is none', async () => {
    render(<Upload />)
    fireEvent.submit(document.querySelector('form'))
    await expectToast({ title: 'Please select files first' })
    expect(post).not.toHaveBeenCalled()
  })

  test('shows the reason when the server refuses the upload', async () => {
    post.mockRejectedValue({ response: { data: { message: 'File size exceeds maximum limit (16MB).' } } })
    await upload()
    await expectToast({ title: 'Upload failed', text: 'File size exceeds maximum limit (16MB).' })
  })
})
