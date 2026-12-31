import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import axios from 'axios'
import Swal from 'sweetalert2'
import Upload from '../src/components/Upload'
import Chat from '../src/components/Chat'
import DocumentManager from '../src/components/DocumentManager'

jest.mock('axios', () => {
  const instance = {
    get: jest.fn(),
    post: jest.fn(),
    interceptors: { request: { use: jest.fn() }, response: { use: jest.fn() } },
  }
  return { __esModule: true, default: { create: () => instance } }
})
jest.mock('sweetalert2', () => ({ fire: jest.fn() }))
jest.mock('../src/components/Message', () => () => null)

const text = (name) => new File(['Rent is 500 per month.'], name, { type: 'text/plain' })

const upload = async (files) => {
  render(<Upload />)
  fireEvent.change(document.querySelector('input[type="file"]'), { target: { files } })
  await screen.findByText(/Selected Documents/)
  fireEvent.submit(document.querySelector('form'))
}

describe('Uploading several files', () => {
  const { get, post } = axios.create()

  const expectSent = (files) => {
    const sent = post.mock.calls[0][1].getAll('files')
    expect(sent).toHaveLength(files.length)
    files.forEach((file, i) => expect(sent[i]).toBe(file)) // toEqual treats any two files as equal
  }

  beforeEach(() => {
    jest.clearAllMocks()
    localStorage.clear()
    get.mockResolvedValue({ data: { status: 'ready', message: 'Ready', processing_complete: true } })
    post.mockResolvedValue({
      data: {
        status: 'success',
        session_id: '5537a9e0...',
        file_info: [
          { filename: 'lease.txt', size: 22, type: 'txt' },
          { filename: 'nda.txt', size: 22, type: 'txt' },
          { filename: 'blank.txt', size: 1, type: 'txt' },
        ],
        batch_results: {
          total_files: 3,
          files_processed: 2,
          failed_files: ['blank.txt'],
          processing_time: 1,
          processing_results: {
            'lease.txt': { success: true },
            'nda.txt': { success: true },
            'blank.txt': { success: false },
          },
        },
      },
    })
  })

  test('sends them in one request and lists the ones that worked', async () => {
    const files = [text('lease.txt'), text('nda.txt'), text('blank.txt')]
    await upload(files)

    expect(await screen.findByText(/2\/3 files.*Failed: blank\.txt/)).toBeInTheDocument()
    expect(post).toHaveBeenCalledTimes(1)
    expect(post.mock.calls[0][0]).toBe('/upload_batch')
    expectSent(files)
    expect(JSON.parse(localStorage.getItem('uploadedDocuments'))).toEqual(
      ['lease.txt', 'nda.txt'].map((fileName) =>
        expect.objectContaining({ fileName, fileSize: 22, fileType: 'txt', status: 'processed', sessionId: '5537a9e0...' })
      )
    )
  })

  test('leaves out a file the server would refuse', async () => {
    const files = [text('lease.txt'), text('nda.txt'), new File(['x'], 'tool.exe')]
    await upload(files)
    await waitFor(() => expect(post).toHaveBeenCalled())
    expectSent(files.slice(0, 2))
  })

  test('does not send files that are too large together', async () => {
    const large = (name) => Object.defineProperty(text(name), 'size', { value: 9 * 1024 * 1024 })
    await upload([large('lease.txt'), large('nda.txt')])
    expect(await screen.findByText(/add up to more than 16MB/)).toBeInTheDocument()
    expect(post).not.toHaveBeenCalled()
  })

  test('shows the reason when the server refuses the upload', async () => {
    post.mockRejectedValue({ response: { data: { message: 'File size exceeds maximum limit (16MB).' } } })
    await upload([text('lease.txt'), text('nda.txt')])
    expect(await screen.findByText(/File size exceeds maximum limit \(16MB\)/)).toBeInTheDocument()
  })

  test('does not show the name of a file that failed before', async () => {
    post.mockRejectedValueOnce(new Error('Network Error'))
    await upload([text('broken.txt')])
    expect(await screen.findByText(/Upload failed: Network Error/)).toBeInTheDocument()

    post.mockReturnValue(new Promise(() => {}))
    fireEvent.change(document.querySelector('input[type="file"]'), { target: { files: [text('lease.txt'), text('nda.txt')] } })
    await screen.findByText('Selected Documents (2)')
    fireEvent.submit(document.querySelector('form'))
    expect(await screen.findByText('Uploading file... 2 files')).toBeInTheDocument()
    expect(screen.queryByText(/broken\.txt/)).toBeNull()
  })

  test.each([
    ['Batch Upload Successful', 'lease.txt', () => {}],
    ['Batch Upload Failed', 'lease.txt', () => post.mockRejectedValue(new Error('Network Error'))],
    ['Batch Upload Error', 'large.txt', () => {}],
  ])('the notification %s does not block the page', async (title, name, prepare) => {
    prepare()
    const file = Object.defineProperty(text(name), 'size', { value: name === 'large.txt' ? 16 * 1024 * 1024 : 22 })
    await upload([file, text('nda.txt')])
    await waitFor(() => expect(Swal.fire).toHaveBeenCalledWith(expect.objectContaining({ title, toast: true })))
  })

  test('the chat counts the documents after an upload and after a delete', async () => {
    Element.prototype.scrollTo = jest.fn()
    jest.spyOn(window, 'confirm').mockReturnValue(true)
    const { unmount } = render(<Chat />)
    expect(screen.getByText('No documents loaded')).toBeInTheDocument()

    await upload([text('lease.txt'), text('nda.txt'), text('blank.txt')])
    expect(await screen.findByText('2 documents loaded')).toBeInTheDocument()
    expect(screen.getAllByText('How long does confidentiality last?')).not.toHaveLength(0) // from the name nda.txt

    render(<DocumentManager />)
    fireEvent.click(screen.getAllByRole('button', { name: 'Delete' })[0])
    expect(await screen.findByText('1 document loaded')).toBeInTheDocument()

    const removed = jest.spyOn(window, 'removeEventListener')
    unmount()
    expect(removed).toHaveBeenCalledWith('storage', expect.any(Function))
  })

  test('the chat counts a single upload', async () => {
    Element.prototype.scrollTo = jest.fn()
    render(<Chat />)
    post.mockResolvedValue({ data: { status: 'success', session_id: '5537a9e0...', message: 'ok' } })
    await upload([text('lease.txt')])
    expect(await screen.findByText('1 document loaded', {}, { timeout: 4000 })).toBeInTheDocument()
  })
})
