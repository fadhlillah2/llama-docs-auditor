import axios, { AxiosResponse } from 'axios';
import type { ChatHistoryEntry, ChatMessage } from '../types/api';

// Browsers treat localhost and 127.0.0.1 as different sites and drop the session cookie
// between them, so the API is called on the hostname the page was opened with
const API_HOST = typeof window === 'undefined' ? '127.0.0.1' : window.location.hostname;
const API_BASE_URL = `http://${API_HOST}:8081`;

// Create axios instance with default configuration
const api = axios.create({
  baseURL: API_BASE_URL,
  withCredentials: true,
  timeout: 300000, // 5 minutes for RAG processing
  headers: {
    'Content-Type': 'application/json',
  },
});

// Request interceptor to add session ID if available
api.interceptors.request.use((config) => {
  const sessionId = localStorage.getItem('rag_session_id');
  if (sessionId) {
    config.headers['X-Session-ID'] = sessionId;
  }
  return config;
});

// Response interceptor to handle session ID
api.interceptors.response.use((response) => {
  // Store session ID if provided
  const sessionId = response.data?.session_id;
  if (sessionId) {
    const previousSessionId = ApiService.getCurrentSessionId();
    ApiService.setCurrentSessionId(sessionId);

    // Cancelling the upload goes back to the session it replaced, as the server does
    response.config.signal?.addEventListener?.('abort', () => {
      if (ApiService.getCurrentSessionId() !== sessionId) return; // another upload finished since
      if (previousSessionId) {
        ApiService.setCurrentSessionId(previousSessionId);
      } else {
        ApiService.clearSession();
      }
    });
  }
  return response;
});

// Types for API responses
export interface UploadResponse {
  message: string;
  status: string;
  session_id: string;
  file_name: string;
  processing_status: string;
}

export interface BatchUploadResponse {
  message: string;
  status: string;
  session_id: string;
  file_info: Array<{
    filename: string;
    size: number;
    type: string;
  }>;
  batch_results: {
    total_files: number;
    files_processed: number;
    failed_files: string[];
    document_count: number;
    processing_time: number;
    processing_results: { [key: string]: any };
  };
}

export interface ChatResponse {
  result: string;
  error?: string;
  session_id?: string;
  sources?: string[];
  confidence?: number;
}

export interface AnalyticsData {
  total_documents: number;
  processed_documents: number;
  processing_documents: number;
  failed_documents: number;
  documents_by_type: { [key: string]: number };
  recent_documents: Array<{
    id: string;
    fileName: string;
    uploadDate: string;
    status: 'processed' | 'processing' | 'failed';
    fileSize: number;
    fileType: string;
    category: string;
    humanReadableSize: string;
  }>;
}

export interface SessionInfo {
  session_id: string;
  file_path: string;
  created_at: string;
  last_accessed: string;
  query_count: number;
  is_ready: boolean;
  processing_status: string;
}

// Convert the last four chat bubbles about the current upload to the turns /ask_ai expects
const toChatHistory = (messages: ChatMessage[]): ChatHistoryEntry[] => {
  const sessionId = ApiService.getCurrentSessionId();
  const isAnswer = (message?: ChatMessage) => message?.position === 'left_bubble' && message.type !== 'error';

  return messages
    .filter((message, index) =>
      message.sessionId &&
      message.sessionId === sessionId &&
      // A question counts only when its answer follows
      (isAnswer(message) || isAnswer(messages[index + 1]))
    )
    .slice(-4)
    .map(({ position, message }) => ({
      type: position === 'right_bubble' ? 'human' : 'ai',
      content: message,
    }));
};

// API Service Functions
export class ApiService {
  /**
   * Create the ID of a new upload. Aborting the signal cancels that upload on the server
   */
  private static createUploadId(signal: AbortSignal): string {
    // crypto.randomUUID is missing on pages opened over plain http
    const uploadId = crypto.getRandomValues(new Uint32Array(4)).join('-');

    signal.addEventListener('abort', () => {
      api.post('/cancel_upload', { upload_id: uploadId })
        .catch(error => console.error('Error cancelling upload:', error));
    });

    return uploadId;
  }

  /**
   * Upload a document for RAG processing
   */
  static async uploadDocument(file: File, signal: AbortSignal): Promise<AxiosResponse<UploadResponse>> {
    const formData = new FormData();
    formData.append('file', file);
    formData.append('upload_id', this.createUploadId(signal));

    return api.post('/upload_file', formData, {
      signal,
      headers: {
        'Content-Type': 'multipart/form-data',
      },
    });
  }

  /**
   * Upload multiple documents for batch RAG processing
   */
  static async uploadBatchDocuments(files: File[], signal: AbortSignal): Promise<AxiosResponse<BatchUploadResponse>> {
    const formData = new FormData();
    files.forEach(file => {
      formData.append('files', file);
    });
    formData.append('upload_id', this.createUploadId(signal));

    return api.post('/upload_batch', formData, {
      signal,
      headers: {
        'Content-Type': 'multipart/form-data',
      },
      timeout: 600000, // 10 minutes for batch processing
    });
  }

  /**
   * Query the RAG system with a question
   */
  static async askQuestion(question: string, chatMessages: ChatMessage[] = []): Promise<AxiosResponse<ChatResponse>> {
    return api.post('/ask_ai', {
      prompt: question,
      chat_history: toChatHistory(chatMessages),
    });
  }

  /**
   * Get analytics data for dashboard
   */
  static async getAnalyticsData(): Promise<AxiosResponse<{ status: string; analytics: AnalyticsData }>> {
    return api.get('/analytics_data');
  }

  /**
   * Get session information
   */
  static async getSessionInfo(): Promise<AxiosResponse<{
    status: string;
    session_info: SessionInfo;
  }>> {
    return api.get('/session/info');
  }

  /**
   * Check processing status
   */
  static async getStatus(signal: AbortSignal): Promise<AxiosResponse<{
    status: string;
    message: string;
    processing_complete?: boolean;
    session_info?: SessionInfo;
  }>> {
    return api.get('/status', { signal });
  }

  /**
   * Get available features
   */
  static async getFeatures(): Promise<AxiosResponse<{
    status: string;
    features: { [key: string]: boolean };
    message: string;
  }>> {
    return api.get('/features');
  }

  /**
   * Get server configuration
   */
  static async getConfig(): Promise<AxiosResponse<{
    status: string;
    config: any;
    message: string;
  }>> {
    return api.get('/config');
  }

  /**
   * Health check
   */
  static async healthCheck(): Promise<AxiosResponse<{ message: string }>> {
    return api.get('/');
  }

  /**
   * Clear current session
   */
  static clearSession(): void {
    localStorage.removeItem('rag_session_id');
  }

  /**
   * Get current session ID
   */
  static getCurrentSessionId(): string | null {
    return localStorage.getItem('rag_session_id');
  }

  /**
   * Set current session ID
   */
  static setCurrentSessionId(sessionId: string): void {
    localStorage.setItem('rag_session_id', sessionId);
  }

  /**
   * Check if we have an active session
   */
  static hasActiveSession(): boolean {
    return !!localStorage.getItem('rag_session_id');
  }

  /**
   * Monitor processing status with polling
   */
  static async pollProcessingStatus(
    signal: AbortSignal,
    onProgress?: (status: string, message: string) => void,
    interval = 2000,
    maxAttempts = 60
  ): Promise<{ status: string; message?: string; session_info?: SessionInfo | undefined }> {
    let attempts = 0;

    while (attempts < maxAttempts) {
      try {
        if (signal.aborted) throw new Error('Upload cancelled');
        const response = await this.getStatus(signal);
        const { status, message, processing_complete, session_info } = response.data;

        if (onProgress) {
          onProgress(status, message);
        }

        if (processing_complete || status === 'ready') {
          return { status: 'completed', session_info };
        }

        if (status === 'failed') {
          return { status: 'error', message };
        }

        // Wait before next poll
        await new Promise(resolve => setTimeout(resolve, interval));
        attempts++;
      } catch (error: any) {
        if (signal.aborted) throw error;

        // 404 means the session is gone, so asking again cannot succeed
        if (error.response?.status === 404) {
          return { status: 'error', message: error.response.data.message };
        }

        console.error('Error polling status:', error);
        attempts++;

        if (attempts >= maxAttempts) {
          throw new Error('Failed to check processing status');
        }

        await new Promise(resolve => setTimeout(resolve, interval));
      }
    }

    throw new Error('Processing timeout - please try again');
  }

  /**
   * Upload and process document with progress monitoring
   */
  static async uploadAndProcess(
    file: File,
    onProgress?: (progress: { stage: string; message: string; progress: number }) => void,
    signal: AbortSignal = new AbortController().signal
  ): Promise<{ success: boolean; session_id?: string; error?: string }> {
    try {
      if (onProgress) {
        onProgress({ stage: 'uploading', message: 'Uploading document...', progress: 10 });
      }

      // Upload document
      const uploadResponse = await this.uploadDocument(file, signal);
      const { session_id, status } = uploadResponse.data;

      if (status !== 'success') {
        return { success: false, error: 'Upload failed' };
      }

      if (onProgress) {
        onProgress({ stage: 'processing', message: 'Processing document...', progress: 30 });
      }

      // Monitor processing
      const processing = await this.pollProcessingStatus(signal, (status, message) => {
        if (onProgress) {
          const progress = status === 'ready' ? 90 :
                         status === 'processing' ? 60 :
                         status === 'in_progress' ? 40 : 30;
          onProgress({ stage: status, message, progress });
        }
      });

      if (processing.status === 'error') {
        return { success: false, error: processing.message || 'Processing failed' };
      }

      if (onProgress) {
        onProgress({ stage: 'completed', message: 'Document processed successfully', progress: 100 });
      }

      return { success: true, session_id };

    } catch (error: any) {
      const errorMessage = error.response?.data?.message || error.message || 'Processing failed';
      return { success: false, error: errorMessage };
    }
  }

  /**
   * Upload and process multiple documents with progress monitoring
   */
  static async uploadBatchAndProcess(
    files: File[],
    onProgress?: (progress: {
      stage: string;
      message: string;
      progress: number;
      currentFile?: string;
      completedFiles?: number;
      totalFiles?: number;
      qualityInfo?: any;
    }) => void,
    signal: AbortSignal = new AbortController().signal
  ): Promise<{
    success: boolean;
    session_id?: string;
    error?: string;
    file_info?: BatchUploadResponse['file_info'];
    batch_results?: any;
  }> {
    try {
      if (onProgress) {
        onProgress({
          stage: 'uploading',
          message: `Uploading ${files.length} files...`,
          progress: 5,
          totalFiles: files.length,
          completedFiles: 0
        });
      }

      // Upload documents in batch
      const uploadResponse = await this.uploadBatchDocuments(files, signal);
      const { session_id, status, file_info, batch_results } = uploadResponse.data;

      if (status !== 'success') {
        return { success: false, error: 'Batch upload failed' };
      }

      if (onProgress) {
        onProgress({
          stage: 'processing',
          message: `Processing ${batch_results.files_processed} of ${batch_results.total_files} files...`,
          progress: 30,
          totalFiles: batch_results.total_files,
          completedFiles: batch_results.files_processed
        });
      }

      // Monitor processing
      const processing = await this.pollProcessingStatus(signal, (status, message) => {
        if (onProgress) {
          const progress = status === 'ready' ? 95 :
                         status === 'processing' ? 70 :
                         status === 'in_progress' ? 50 : 40;
          onProgress({
            stage: status,
            message: `Batch processing: ${message}`,
            progress,
            totalFiles: batch_results.total_files,
            completedFiles: batch_results.files_processed
          });
        }
      });

      if (processing.status === 'error') {
        return { success: false, error: processing.message || 'Batch processing failed' };
      }

      if (onProgress) {
        onProgress({
          stage: 'completed',
          message: `Batch processing complete: ${batch_results.files_processed}/${batch_results.total_files} files processed successfully`,
          progress: 100,
          totalFiles: batch_results.total_files,
          completedFiles: batch_results.files_processed,
          qualityInfo: batch_results.processing_results
        });
      }

      return {
        success: true,
        session_id,
        file_info,
        batch_results
      };

    } catch (error: any) {
      const errorMessage = error.response?.data?.message || error.message || 'Batch processing failed';
      return { success: false, error: errorMessage };
    }
  }
}

export default ApiService;