import { useState, FormEvent, useCallback, useEffect, useRef, DragEvent } from "react";
import Swal from 'sweetalert2';
import { UploadProgressIndicator } from "../components/LoadingSpinner";
import EnhancedProgressIndicator from "../components/EnhancedProgressIndicator";
import ApiService from "../services/api";
import type { NotificationConfig } from "../types/api";


interface DocumentPreview {
  file: File;
  id: string;
  name: string;
  size: string;
  type: string;
  lastModified: string;
  preview?: string; // For image previews
}

function Upload(): JSX.Element {
  const [isUploading, setIsUploading] = useState<boolean>(false);
  const uploadController = useRef<AbortController | null>(null); // aborted when the current upload is cancelled
  const [uploadStatus, setUploadStatus] = useState<string>('');
  const [uploadProgress, setUploadProgress] = useState<number>(0);
  const [uploadStage, setUploadStage] = useState<'uploading' | 'processing' | 'complete' | 'error'>('uploading');
  const [fileName, setFileName] = useState<string>('');
  const [enableMultiUpload, setEnableMultiUpload] = useState<boolean>(false);

  // Enhanced upload states
  const [isDragOver, setIsDragOver] = useState<boolean>(false);
  const [documentPreviews, setDocumentPreviews] = useState<DocumentPreview[]>([]);
  const [selectedFiles, setSelectedFiles] = useState<File[]>([]);

  // Enhanced progress states
  const [showEnhancedProgress, setShowEnhancedProgress] = useState<boolean>(false);
  const [currentProcessingFile, setCurrentProcessingFile] = useState<File | null>(null);

  useEffect(() => {
    // The progress box scrolls with the panel, so its cancel button would be out of view
    if (showEnhancedProgress) document.querySelector('.tab-content')?.scrollTo({ top: 0, behavior: 'instant' });
  }, [showEnhancedProgress]);

  const cancelUpload = (): void => {
    uploadController.current?.abort();
    setShowEnhancedProgress(false);
    setCurrentProcessingFile(null);
    setIsUploading(false);
    setUploadStatus('Upload cancelled.');
  };

  const showSwalNotification = (config: NotificationConfig): void => {
    // Clear of the chat buttons on wide screens and of the menu button on phones
    Swal.fire({ ...config, position: window.innerWidth > 768 ? 'top' : 'top-right' });
  };

  // Enhanced upload functions
  const formatFileSize = (bytes: number): string => {
    if (bytes === 0) return '0 Bytes';
    const k = 1024;
    const sizes = ['Bytes', 'KB', 'MB', 'GB'];
    const i = Math.floor(Math.log(bytes) / Math.log(k));
    return parseFloat((bytes / Math.pow(k, i)).toFixed(2)) + ' ' + sizes[i];
  };

  const getFileType = (fileName: string): string => {
    const extension = fileName.toLowerCase().split('.').pop();
    switch (extension) {
      case 'pdf': return 'PDF Document';
      case 'doc':
      case 'docx': return 'Word Document';
      case 'txt': return 'Text Document';
      case 'png': return 'PNG Image';
      case 'jpg':
      case 'jpeg': return 'JPEG Image';
      case 'tiff': return 'TIFF Image';
      case 'bmp': return 'Bitmap Image';
      case 'gif': return 'GIF Image';
      default: return 'Unknown Document';
    }
  };

  const createDocumentPreview = (file: File): Promise<DocumentPreview> => {
    return new Promise((resolve) => {
      const basePreview = {
        file,
        id: `${file.name}-${Date.now()}`,
        name: file.name,
        size: formatFileSize(file.size),
        type: getFileType(file.name),
        lastModified: new Date(file.lastModified).toLocaleDateString()
      };

      // Generate preview for image files
      if (file.type.startsWith('image/')) {
        const reader = new FileReader();
        reader.onload = (e) => {
          resolve({
            ...basePreview,
            preview: e.target?.result as string
          });
        };
        reader.onerror = () => resolve(basePreview);
        reader.readAsDataURL(file);
      } else {
        resolve(basePreview);
      }
    });
  };

  const validateFile = (file: File): { isValid: boolean; error?: string } => {
    const allowedTypes = ['.pdf', '.doc', '.docx', '.txt', '.png', '.jpg', '.jpeg', '.tiff', '.bmp', '.gif'];
    const isValidType = allowedTypes.some(type => file.name.toLowerCase().endsWith(type));

    if (!isValidType) {
      return { isValid: false, error: 'Invalid file type. Please select PDF, DOC, DOCX, TXT, or image files (PNG, JPG, JPEG, TIFF, BMP, GIF).' };
    }

    const maxSize = 16 * 1024 * 1024; // 16MB
    if (file.size > maxSize) {
      return { isValid: false, error: 'File too large. Maximum size is 16MB.' };
    }

    return { isValid: true };
  };

  const selectFiles = (files: File[]): void => {
    const validFiles = files.filter(file => validateFile(file).isValid);

    if (validFiles.length === 0) {
      showSwalNotification({
        title: "No valid files",
        text: "Please select only PDF, DOC, DOCX, or TXT files under 16MB.",
        icon: "warning",
        toast: true,
        timer: 3000,
        timerProgressBar: true,
        showConfirmButton: false,
      });
      return;
    }

    // Generate previews asynchronously for image files
    Promise.all(validFiles.map(createDocumentPreview)).then(previews => {
      setDocumentPreviews(previews);
    });
    setSelectedFiles(validFiles);

    if (validFiles.length !== files.length) {
      const invalidCount = files.length - validFiles.length;
      showSwalNotification({
        title: "Some files were skipped",
        text: `${invalidCount} file(s) were invalid and not added.`,
        icon: "info",
        toast: true,
        timer: 3000,
        timerProgressBar: true,
        showConfirmButton: false,
      });
    }
  };

  const handleDragOver = useCallback((e: DragEvent<HTMLDivElement>) => {
    e.preventDefault();
    e.stopPropagation();
    setIsDragOver(true);
  }, []);

  const handleDragLeave = useCallback((e: DragEvent<HTMLDivElement>) => {
    e.preventDefault();
    e.stopPropagation();
    setIsDragOver(false);
  }, []);

  const handleDrop = useCallback((e: DragEvent<HTMLDivElement>) => {
    e.preventDefault();
    e.stopPropagation();
    setIsDragOver(false);

    selectFiles(Array.from(e.dataTransfer.files));
  }, []);

  const handleFileSelect = useCallback((e: React.ChangeEvent<HTMLInputElement>) => {
    if (e.target.files) selectFiles(Array.from(e.target.files));
  }, []);

  const removeDocumentPreview = useCallback((id: string) => {
    setDocumentPreviews(prev => prev.filter(preview => preview.id !== id));

    setSelectedFiles(prev => prev.filter(file => documentPreviews.find(preview => preview.id === id)?.file !== file));
  }, [documentPreviews]);

  const clearAllPreviews = useCallback(() => {
    setDocumentPreviews([]);
    setSelectedFiles([]);
    // Clear file input
    const fileInput = document.getElementById('formFile') as HTMLInputElement;
    if (fileInput) fileInput.value = '';
  }, []);

  const uploadSingleFile = async (file: File, signal: AbortSignal): Promise<{success: boolean, error?: string}> => {
    try {
      const allowedTypes = ['.pdf', '.doc', '.docx', '.txt', '.png', '.jpg', '.jpeg', '.tiff', '.bmp', '.gif'];
      const isValidType = allowedTypes.some(type => file.name.toLowerCase().endsWith(type));

      if (!isValidType) return { success: false, error: 'Invalid file type' };

      const maxSize = 16 * 1024 * 1024;
      if (file.size > maxSize) return { success: false, error: 'File too large' };

      // Use ApiService for upload with progress monitoring
      const result = await ApiService.uploadAndProcess(file, (progress) => {
        if (signal.aborted) return;
        setUploadProgress(progress.progress);
        setUploadStage(progress.stage === 'completed' ? 'complete' :
                     progress.stage === 'error' ? 'error' : 'processing');
      }, signal);

      if (result.success && result.session_id) {
        // Save to localStorage
        const newDocument = {
          id: result.session_id || `doc-${Date.now()}-${Math.random().toString(36).substring(2, 9)}`,
          fileName: file.name,
          fileSize: file.size,
          uploadDate: new Date().toISOString(),
          status: 'processed' as const,
          sessionId: result.session_id,
          fileType: file.type || 'application/octet-stream'
        };

        const existingDocs = localStorage.getItem('uploadedDocuments');
        const documents = existingDocs ? JSON.parse(existingDocs) : [];
        documents.push(newDocument);
        localStorage.setItem('uploadedDocuments', JSON.stringify(documents));
        window.dispatchEvent(new Event('storage')); // browsers only tell other tabs

        return { success: true };
      } else {
        return { success: false, error: result.error || 'Upload failed' };
      }
    } catch (error: any) {
      console.error('Upload error:', error);
      return { success: false, error: error.message || 'Upload failed' };
    }
  };

  const processBatchUpload = async (files: File[], signal: AbortSignal): Promise<void> => {
    try {
      // The server limits the whole request, not each file
      if (files.reduce((total, file) => total + file.size, 0) > 16 * 1024 * 1024) {
        throw new Error('These files add up to more than 16MB. Upload fewer files at a time.');
      }

      setUploadStatus(`📁 Processing ${files.length} files in batch mode...`);
      setShowEnhancedProgress(true);
      setCurrentProcessingFile(files[0] ?? null);

      const result = await ApiService.uploadBatchAndProcess(files, (progress) => {
        if (signal.aborted) return;
        setUploadProgress(progress.progress);
        setUploadStage(progress.stage as any);
        setUploadStatus(progress.message);

        if (progress.totalFiles && progress.completedFiles) {
          setCurrentProcessingFile(files[Math.min(progress.completedFiles, files.length - 1)] ?? null);
        }
      }, signal);
      if (signal.aborted) return;

      if (result.success) {
        setUploadProgress(100);
        setUploadStage('complete');

        const { files_processed, total_files, processing_time, failed_files, processing_results } = result.batch_results || {};
        const successMessage = `✅ Batch processing complete! ${files_processed}/${total_files} files processed successfully in ${processing_time?.toFixed(1) || 'unknown'}s${failed_files?.length ? `. Failed: ${failed_files.join(', ')}` : ''}`;
        setUploadStatus(successMessage);

        showSwalNotification({
          title: "Batch Upload Successful",
          html: `
            <div class="text-left">
              <p class="font-semibold">Batch Processing Complete!</p>
              <p>Successfully processed: <strong>${files_processed}/${total_files}</strong> files</p>
              <p>Processing time: <strong>${processing_time?.toFixed(1) || 'unknown'}s</strong></p>
              ${result.batch_results?.failed_files?.length > 0 ?
                `<p class="text-orange-500">Failed files: ${result.batch_results.failed_files.length}</p>` : ''
              }
            </div>
          `,
          icon: files_processed === total_files ? "success" : "warning",
          toast: true,
          timer: 6000,
          timerProgressBar: true,
          showConfirmButton: false,
        });

        // Save batch results to localStorage
        localStorage.setItem('batch_results', JSON.stringify(result.batch_results));
        const newDocuments = (result.file_info || [])
          .filter(file => processing_results?.[file.filename]?.success)
          .map(file => ({
            id: `${result.session_id}-${file.filename}`,
            fileName: file.filename,
            fileSize: file.size,
            uploadDate: new Date().toISOString(),
            status: 'processed' as const,
            sessionId: result.session_id,
            fileType: file.type
          }));
        const existingDocs = localStorage.getItem('uploadedDocuments');
        localStorage.setItem('uploadedDocuments', JSON.stringify([...(existingDocs ? JSON.parse(existingDocs) : []), ...newDocuments]));
        window.dispatchEvent(new Event('storage')); // browsers only tell other tabs

      } else {
        setUploadStage('error');
        setUploadStatus(`❌ Batch upload failed: ${result.error}`);

        showSwalNotification({
          title: "Batch Upload Failed",
          text: result.error || 'Unknown error occurred',
          icon: "error",
          toast: true,
          timer: 5000,
          timerProgressBar: true,
          showConfirmButton: false,
        });
      }

    } catch (error: any) {
      console.error('Batch upload error:', error);
      setUploadStage('error');
      setUploadStatus(`❌ Batch upload failed: ${error.message}`);

      showSwalNotification({
        title: "Batch Upload Error",
        text: error.message || 'An error occurred during batch upload',
        icon: "error",
        toast: true,
        timer: 5000,
        timerProgressBar: true,
        showConfirmButton: false,
      });
    }
  };

  const handleFileSubmit = async (e: FormEvent<HTMLFormElement>): Promise<void> => {
    e.preventDefault();
    setIsUploading(true);
    setUploadStatus('');
    setUploadProgress(0);
    setUploadStage('uploading');

    // Use selected files from our enhanced interface
    const files = selectedFiles;

    if (files.length === 0) {
      showSwalNotification({
        title: "Please select files first",
        text: "Drag and drop files or click to browse",
        icon: "warning",
        toast: true,
        timer: 3000,
        timerProgressBar: true,
        showConfirmButton: false,
      });
      setIsUploading(false);
      setUploadStage('error');
      return;
    }

    setFileName(files.length > 1 ? `${files.length} files` : files[0]?.name ?? '');
    uploadController.current = new AbortController();
    const { signal } = uploadController.current;

    // Handle multiple files
    if (files.length > 1) {
      await processBatchUpload(files, signal);
      if (signal.aborted) return;
      setShowEnhancedProgress(false);
      setIsUploading(false);
      return;
    }

    // Single file upload
    const selectedFile = files[0];
    if (!selectedFile) return;

    // Additional validation is already done during file selection
    const validation = validateFile(selectedFile);
    if (!validation.isValid) {
      showSwalNotification({
        title: "Validation Error",
        text: validation.error || "Invalid file",
        icon: "warning",
        toast: true,
        timer: 3000,
        timerProgressBar: true,
        showConfirmButton: false,
      });
      setIsUploading(false);
      setUploadStage('error');
      return;
    }

    // Show enhanced progress indicator
    setCurrentProcessingFile(selectedFile);
    setShowEnhancedProgress(true);

    // Start upload progress simulation
    setUploadProgress(10);

    try {
      const result = await uploadSingleFile(selectedFile, signal);
      if (signal.aborted) return;
      if (!result.success) {
        throw new Error(result.error || 'Upload failed');
      }

      setUploadProgress(100);
      setUploadStage('complete');
      setUploadStatus(`✅ File uploaded successfully! Session ID: ${ApiService.getCurrentSessionId()}`);

      showSwalNotification({
        title: "File uploaded successfully!",
        text: "You can now chat with your document using the chat interface.",
        icon: "success",
        toast: true,
        timer: 5000,
        timerProgressBar: true,
        showConfirmButton: false,
      });

      clearAllPreviews();
    } catch (error: unknown) {
      const errorMessage = error instanceof Error ? error.message : 'Unknown error occurred';
      console.error("Error uploading the file:", error);

      setUploadStage('error');
      setUploadStatus('❌ Upload failed: ' + errorMessage);

      showSwalNotification({
        title: "Upload failed",
        text: errorMessage,
        icon: "error",
        toast: true,
        timer: 5000,
        timerProgressBar: true,
        showConfirmButton: false,
      });
    } finally {
      if (!signal.aborted) {
        setShowEnhancedProgress(false);
        setIsUploading(false);
      }
    }
  };

  return (
    <div className="container-fluid pt-5 px-2">
      <section id="about" className="py-10 text-white">
        <div className="text-center mt-8">
          <h2 className="text-3xl font-bold mb-6 px-4 text-cyan-400 drop-shadow-lg">
            📁 Upload Your Documents
          </h2>
          <p className="text-lg text-gray-200 mb-8 px-4 max-w-2xl mx-auto leading-relaxed">
            Drag and drop your contract documents or click to browse.
            <br />
            Supports PDF, DOCX, DOC, and TXT files up to 16MB.
          </p>

          <div className="mb-6 px-4">
            <label className="flex items-center justify-center space-x-2 cursor-pointer">
              <input
                type="checkbox"
                checked={enableMultiUpload}
                onChange={(e) => setEnableMultiUpload(e.target.checked)}
                className="w-4 h-4 text-cyan-600 bg-gray-100 border-gray-300 rounded focus:ring-cyan-500"
                disabled={isUploading}
              />
              <span className="text-sm text-gray-300">
                Enable multi-file upload (up to 16MB in total)
              </span>
            </label>
          </div>
          
          <div role="status">
            {uploadStatus && !isUploading && (
              <div className="mb-4 p-3 rounded-lg bg-gray-800 border border-gray-600">
                <p className="text-sm">{uploadStatus}</p>
              </div>
            )}
          </div>

          {isUploading && (
            <div className="mb-6">
              {/* The progress box closes by itself before a long upload is done */}
              {!showEnhancedProgress && (
                <button
                  type="button"
                  onClick={cancelUpload}
                  className="mb-3 text-xs text-gray-600 hover:text-gray-800 transition-colors underline"
                >
                  Cancel upload
                </button>
              )}
              <UploadProgressIndicator
                fileName={fileName}
                progress={uploadProgress}
                status={uploadStage}
              />
            </div>
          )}

          {/* Enhanced Document Preview Area */}
          {documentPreviews.length > 0 && !isUploading && (
            <div className="mb-6 px-4 max-w-4xl mx-auto">
              <div className="bg-gray-800 rounded-lg border border-gray-600 p-4">
                <div className="flex justify-between items-center mb-3">
                  <h3 className="text-sm font-medium text-white">
                    Selected Documents ({documentPreviews.length})
                  </h3>
                  <button
                    onClick={clearAllPreviews}
                    className="text-xs text-red-400 hover:text-red-300 transition-colors"
                    disabled={isUploading}
                  >
                    Clear All
                  </button>
                </div>
                <div className="grid gap-3 max-h-60 overflow-y-auto">
                  {documentPreviews.map((preview) => (
                    <div key={preview.id} className="flex items-center justify-between bg-gray-700 rounded-lg p-3">
                      <div className="flex items-center space-x-3">
                        {preview.preview ? (
                          <div className="w-12 h-12 flex-shrink-0 rounded overflow-hidden border border-gray-600">
                            <img
                              src={preview.preview}
                              alt={preview.name}
                              className="w-full h-full object-cover"
                            />
                          </div>
                        ) : (
                          <div className="text-cyan-400 text-xl">
                            {preview.type.includes('PDF') ? '📄' : preview.type.includes('Word') ? '📝' : '📃'}
                          </div>
                        )}
                        <div className="flex-1 min-w-0">
                          <p className="text-sm text-white font-medium truncate">
                            {preview.name}
                          </p>
                          <p className="text-xs text-gray-400">
                            {preview.size} • {preview.type} • {preview.lastModified}
                          </p>
                        </div>
                      </div>
                      <button
                        onClick={() => removeDocumentPreview(preview.id)}
                        className="text-red-400 hover:text-red-300 transition-colors"
                        disabled={isUploading}
                      >
                        <svg className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                          <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M6 18L18 6M6 6l12 12" />
                        </svg>
                      </button>
                    </div>
                  ))}
                </div>
              </div>
            </div>
          )}

          {/* Enhanced Drag & Drop Area */}
          <form encType="multipart/form-data" onSubmit={handleFileSubmit} className="max-w-4xl mx-auto">
            <div className="mb-3 px-4">
              <div
                className={`relative border-2 border-dashed rounded-lg p-8 text-center transition-all duration-200 ${
                  isDragOver
                    ? 'border-cyan-400 bg-cyan-900/20 bg-opacity-50'
                    : 'border-gray-600 bg-gray-800/50 bg-opacity-50 hover:border-gray-500'
                } ${isUploading ? 'opacity-50 cursor-not-allowed' : 'cursor-pointer'}`}
                onDragOver={handleDragOver}
                onDragLeave={handleDragLeave}
                onDrop={handleDrop}
                onClick={() => document.getElementById('formFile')?.click()}
              >
                <div className="space-y-4">
                  <div className="text-cyan-400 mx-auto">
                    <svg className="w-12 h-12 mx-auto" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                      <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.5} d="M7 16a4 4 0 01-.88-7.903A5 5 0 1115.9 6L16 6a5 5 0 011 9.9M15 13l-3-3m0 0l-3 3m3-3v12" />
                    </svg>
                  </div>
                  <div>
                    <p className="text-lg font-medium text-white">
                      {isDragOver ? 'Drop your files here' : 'Drag & drop your documents here'}
                    </p>
                    <p className="text-sm text-gray-400 mt-1">
                      or click to browse from your computer
                    </p>
                  </div>
                  <div className="pt-4 border-t border-gray-600">
                    <div className="space-y-3">
                      <p className="text-xs text-gray-500 text-center uppercase tracking-wider">Supported formats</p>
                      <div className="flex items-center justify-center gap-2">
                        <div className="flex items-center space-x-1 px-2 py-1 bg-gray-700/50 rounded border border-gray-600">
                          <span className="w-1.5 h-1.5 bg-red-400 rounded-full"></span>
                          <span className="text-xs font-medium text-gray-300">PDF</span>
                        </div>
                        <div className="flex items-center space-x-1 px-2 py-1 bg-gray-700/50 rounded border border-gray-600">
                          <span className="w-1.5 h-1.5 bg-blue-400 rounded-full"></span>
                          <span className="text-xs font-medium text-gray-300">DOCX</span>
                        </div>
                        <div className="flex items-center space-x-1 px-2 py-1 bg-gray-700/50 rounded border border-gray-600">
                          <span className="w-1.5 h-1.5 bg-blue-300 rounded-full"></span>
                          <span className="text-xs font-medium text-gray-300">DOC</span>
                        </div>
                        <div className="flex items-center space-x-1 px-2 py-1 bg-gray-700/50 rounded border border-gray-600">
                          <span className="w-1.5 h-1.5 bg-gray-400 rounded-full"></span>
                          <span className="text-xs font-medium text-gray-300">TXT</span>
                        </div>
                      </div>
                      <div className="text-center">
                        <span className="inline-flex items-center text-xs text-gray-500">
                          <svg className="w-3 h-3 mr-1" fill="currentColor" viewBox="0 0 20 20">
                            <path fillRule="evenodd" d="M18 10a8 8 0 11-16 0 8 8 0 0116 0zm-7-4a1 1 0 11-2 0 1 1 0 012 0zM9 9a1 1 0 000 2v3a1 1 0 001 1h1a1 1 0 100-2v-3a1 1 0 00-1-1H9z" clipRule="evenodd" />
                          </svg>
                          Maximum file size: 16MB
                        </span>
                      </div>
                    </div>
                  </div>
                </div>
                <input
                  name="file"
                  className="hidden"
                  type="file"
                  id="formFile"
                  accept=".pdf,.doc,.docx,.txt,.png,.jpg,.jpeg,.tiff,.bmp,.gif"
                  multiple={enableMultiUpload}
                  disabled={isUploading}
                  onChange={handleFileSelect}
                />
              </div>
            </div>
            
            <div className="px-4">
              <button
                type="submit"
                disabled={isUploading || documentPreviews.length === 0}
                className={`text-white font-semibold rounded-xl text-base px-8 py-3.5 w-full inline-flex items-center justify-center transition-all duration-300 transform hover:scale-[1.02] ${
                  isUploading
                    ? 'bg-gradient-to-r from-gray-600 to-gray-700 cursor-not-allowed opacity-75'
                    : 'bg-gradient-to-r from-cyan-600 to-blue-600 hover:from-cyan-700 hover:to-blue-700 focus:ring-4 focus:ring-cyan-300 shadow-lg hover:shadow-xl'
                } ${documentPreviews.length === 0 && !isUploading ? 'opacity-50 cursor-not-allowed' : ''}`}
                aria-label={isUploading ? `${uploadStage === 'uploading' ? 'Uploading' : 'Processing'} files` : "Upload and analyze documents"}
              >
              {isUploading ? (
                <>
                  <svg
                    aria-hidden="true"
                    role="status"
                    className="inline w-5 h-5 mr-2 text-white animate-spin"
                    viewBox="0 0 24 24"
                    fill="none"
                    xmlns="http://www.w3.org/2000/svg"
                  >
                    <circle
                      className="opacity-25"
                      cx="12"
                      cy="12"
                      r="10"
                      stroke="currentColor"
                      strokeWidth="4"
                    />
                    <path
                      className="opacity-75"
                      fill="currentColor"
                      d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4zm2 5.291A7.962 7.962 0 014 12H0c0 3.042 1.135 5.824 3 7.938l3-2.647z"
                    />
                  </svg>
                  {uploadStage === 'uploading' ? '🚀 Uploading Documents...' : '🔄 Processing Documents...'}
                </>
              ) : (
                <>
                  <svg className="w-5 h-5 mr-2" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                    <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M7 16a4 4 0 01-.88-7.903A5 5 0 1115.9 6L16 6a5 5 0 011 9.9M15 13l-3-3m0 0l-3 3m3-3v12" />
                  </svg>
                  {documentPreviews.length === 0 ? '📁 Select Documents to Upload' : `📤 Upload ${documentPreviews.length} Document${documentPreviews.length > 1 ? 's' : ''}`}
                </>
              )}
              </button>

              {documentPreviews.length > 0 && !isUploading && (
                <div className="mt-3 text-center">
                  <button
                    type="button"
                    onClick={clearAllPreviews}
                    className="text-xs text-gray-400 hover:text-gray-300 transition-colors underline"
                  >
                    Clear selected documents
                  </button>
                </div>
              )}
            </div>
          </form>
        </div>
      </section>

      {/* Enhanced Progress Indicator, mounted anew so that each upload starts at zero */}
      {showEnhancedProgress && (
        <EnhancedProgressIndicator
          isActive
          fileName={currentProcessingFile?.name}
          fileType={currentProcessingFile?.type.split('/')[1]?.toUpperCase() || 'FILE'}
          fileSize={currentProcessingFile ? `${(currentProcessingFile.size / 1024 / 1024).toFixed(2)} MB` : undefined}
          onComplete={() => {
            setShowEnhancedProgress(false);
            setCurrentProcessingFile(null);
          }}
          onCancel={cancelUpload}
        />
      )}
    </div>
  );
}

export default Upload;