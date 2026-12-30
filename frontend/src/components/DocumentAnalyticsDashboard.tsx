import React, { useState, useEffect } from 'react';
import { motion, AnimatePresence } from 'framer-motion';
import {
  DocumentTextIcon,
  ChartBarIcon,
  ExclamationTriangleIcon,
  CheckCircleIcon,
  ClockIcon,
  ShareIcon,
  ArrowDownTrayIcon,
  EyeIcon,
  CurrencyDollarIcon,
  ScaleIcon,
  CalendarIcon,
  UserGroupIcon
} from '@heroicons/react/24/outline';
import ApiService, { AnalyticsData } from '../services/api';

type DocumentCounts = Omit<AnalyticsData, 'recent_documents'>;

interface DocumentAnalyticsProps {
  documents: any[];
  className?: string;
  onDocumentSelect?: (document: any) => void;
}

const DocumentAnalyticsDashboard: React.FC<DocumentAnalyticsProps> = ({
  documents,
  className = '',
  onDocumentSelect
}) => {
  const [analytics, setAnalytics] = useState<DocumentCounts | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [selectedTimeRange, setSelectedTimeRange] = useState<'7d' | '30d' | '90d'>('30d');
  const [activeTab, setActiveTab] = useState<'overview' | 'comparison'>('overview');
  const [refreshing, setRefreshing] = useState(false);

  // Load real analytics data from API
  const loadAnalyticsData = async () => {
    try {
      setError(null);
      const response = await ApiService.getAnalyticsData();
      const { analytics } = response.data;

      setAnalytics(analytics);

    } catch (error: any) {
      console.error('Failed to load analytics data:', error);
      setError(error.response?.data?.error || 'Failed to load analytics data');

      // Fall back to localStorage data if API fails
      const localData = getLocalAnalyticsData();
      if (localData) {
        setAnalytics(localData);
      }
    } finally {
      setLoading(false);
    }
  };

  // Get analytics data from localStorage as fallback
  const getLocalAnalyticsData = (): DocumentCounts | null => {
    try {
      const savedDocs = localStorage.getItem('uploadedDocuments');
      if (!savedDocs) return null;

      const parsedDocs = JSON.parse(savedDocs);

      const documentsByType: { [key: string]: number } = {};
      parsedDocs.forEach((d: any) => {
        const type = d.fileName.split('.').pop().toUpperCase();
        documentsByType[type] = (documentsByType[type] || 0) + 1;
      });

      return {
        total_documents: parsedDocs.length,
        processed_documents: parsedDocs.filter((d: any) => d.status === 'processed').length,
        processing_documents: parsedDocs.filter((d: any) => d.status === 'processing').length,
        failed_documents: parsedDocs.filter((d: any) => d.status === 'error').length,
        documents_by_type: documentsByType
      };
    } catch (error) {
      console.error('Error loading local analytics data:', error);
      return null;
    }
  };

  // Refresh analytics data
  const refreshAnalytics = async () => {
    setRefreshing(true);
    await loadAnalyticsData();
    setRefreshing(false);
  };

  // Load analytics on component mount
  useEffect(() => {
    loadAnalyticsData();
  }, [selectedTimeRange]);

  if (loading) {
    return (
      <div className={`bg-white rounded-lg shadow-sm border border-gray-200 p-6 ${className}`}>
        <div className="animate-pulse">
          <div className="h-8 bg-gray-200 rounded w-1/3 mb-6"></div>
          <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-4 mb-6">
            {[1, 2, 3, 4].map(i => (
              <div key={i} className="h-24 bg-gray-200 rounded"></div>
            ))}
          </div>
          <div className="h-64 bg-gray-200 rounded"></div>
        </div>
      </div>
    );
  }

  if (!analytics) {
    return (
      <div className={`bg-white rounded-lg shadow-sm border border-gray-200 p-6 ${className}`}>
        <div className="text-center py-8">
          <ChartBarIcon className="w-12 h-12 text-gray-400 mx-auto mb-4" />
          <h3 className="text-lg font-medium text-gray-900 mb-2">No analytics available</h3>
          <p className="text-gray-500">Upload documents to see analytics.</p>
        </div>
      </div>
    );
  }

  return (
    <div className={`bg-white rounded-lg shadow-sm border border-gray-200 ${className}`}>
      {/* Header */}
      <div className="px-6 py-4 border-b border-gray-200">
        <div className="flex items-center justify-between">
          <div>
            <h3 className="text-lg font-medium text-gray-900">Document Analytics</h3>
            <p className="text-sm text-gray-500 mt-1">
              Documents in your latest upload by processing status and file type
            </p>
          </div>

          <div className="flex items-center space-x-3">
            {/* Refresh Button */}
            <button
              onClick={refreshAnalytics}
              disabled={refreshing}
              className="inline-flex items-center px-3 py-1.5 border border-gray-300 shadow-sm text-xs font-medium rounded text-gray-700 bg-white hover:bg-gray-50 disabled:opacity-50"
            >
              <svg className={`w-4 h-4 mr-1 ${refreshing ? 'animate-spin' : ''}`} fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M4 4v5h.582m15.356 2A8.001 8.001 0 004.582 9m0 0H9m11 11v-5h-.581m0 0a8.003 8.003 0 01-15.357-2m15.357 2H15" />
              </svg>
              Refresh
            </button>

            {/* Time Range Selector */}
            <select
              value={selectedTimeRange}
              onChange={(e) => setSelectedTimeRange(e.target.value as '7d' | '30d' | '90d')}
              className="text-sm border border-gray-300 rounded-md px-3 py-1.5 focus:outline-none focus:ring-2 focus:ring-cyan-500"
            >
              <option value="7d">Last 7 days</option>
              <option value="30d">Last 30 days</option>
              <option value="90d">Last 90 days</option>
            </select>

            {/* Export Button */}
            <button className="inline-flex items-center px-3 py-1.5 border border-gray-300 shadow-sm text-xs font-medium rounded text-gray-700 bg-white hover:bg-gray-50">
              <ArrowDownTrayIcon className="w-4 h-4 mr-1" />
              Export
            </button>
          </div>
        </div>
      </div>

      {/* Tabs */}
      <div className="border-b border-gray-200">
        <nav className="flex space-x-8 px-6" aria-label="Tabs">
          {['overview', 'comparison'].map((tab) => (
            <button
              key={tab}
              onClick={() => setActiveTab(tab as any)}
              className={`py-4 px-1 border-b-2 font-medium text-sm capitalize ${
                activeTab === tab
                  ? 'border-cyan-500 text-cyan-600'
                  : 'border-transparent text-gray-500 hover:text-gray-700 hover:border-gray-300'
              }`}
            >
              {tab}
            </button>
          ))}
        </nav>
      </div>

      <div className="p-6">
        <AnimatePresence mode="wait">
          {activeTab === 'overview' && (
            <motion.div
              key="overview"
              initial={{ opacity: 0, y: 10 }}
              animate={{ opacity: 1, y: 0 }}
              exit={{ opacity: 0, y: -10 }}
              transition={{ duration: 0.2 }}
            >
              {/* KPI Cards */}
              <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-4 mb-6">
                <motion.div
                  initial={{ scale: 0.95 }}
                  animate={{ scale: 1 }}
                  transition={{ delay: 0.1 }}
                  className="bg-gradient-to-br from-blue-50 to-blue-100 p-4 rounded-lg border border-blue-200"
                >
                  <div className="flex items-center justify-between">
                    <div>
                      <p className="text-blue-600 text-sm font-medium">Total Documents</p>
                      <p className="text-2xl font-bold text-blue-900">{analytics.total_documents}</p>
                    </div>
                    <DocumentTextIcon className="w-8 h-8 text-blue-500" />
                  </div>
                </motion.div>

                <motion.div
                  initial={{ scale: 0.95 }}
                  animate={{ scale: 1 }}
                  transition={{ delay: 0.2 }}
                  className="bg-gradient-to-br from-green-50 to-green-100 p-4 rounded-lg border border-green-200"
                >
                  <div className="flex items-center justify-between">
                    <div>
                      <p className="text-green-600 text-sm font-medium">Processed</p>
                      <p className="text-2xl font-bold text-green-900">{analytics.processed_documents}</p>
                    </div>
                    <CheckCircleIcon className="w-8 h-8 text-green-500" />
                  </div>
                </motion.div>

                <motion.div
                  initial={{ scale: 0.95 }}
                  animate={{ scale: 1 }}
                  transition={{ delay: 0.3 }}
                  className="bg-gradient-to-br from-purple-50 to-purple-100 p-4 rounded-lg border border-purple-200"
                >
                  <div className="flex items-center justify-between">
                    <div>
                      <p className="text-purple-600 text-sm font-medium">Processing</p>
                      <p className="text-2xl font-bold text-purple-900">{analytics.processing_documents}</p>
                    </div>
                    <ClockIcon className="w-8 h-8 text-purple-500" />
                  </div>
                </motion.div>

                <motion.div
                  initial={{ scale: 0.95 }}
                  animate={{ scale: 1 }}
                  transition={{ delay: 0.4 }}
                  className="bg-gradient-to-br from-red-50 to-red-100 p-4 rounded-lg border border-red-200"
                >
                  <div className="flex items-center justify-between">
                    <div>
                      <p className="text-red-600 text-sm font-medium">Failed</p>
                      <p className="text-2xl font-bold text-red-900">{analytics.failed_documents}</p>
                    </div>
                    <ExclamationTriangleIcon className="w-8 h-8 text-red-500" />
                  </div>
                </motion.div>
              </div>

              {/* Document Types Distribution */}
              <div className="bg-gray-50 p-4 rounded-lg">
                <h4 className="text-sm font-medium text-gray-900 mb-4">Document Types</h4>
                <div className="space-y-3">
                  {Object.entries(analytics.documents_by_type).map(([type, count]) => (
                    <div key={type} className="flex items-center justify-between">
                      <span className="text-sm text-gray-600">{type}</span>
                      <div className="flex items-center">
                        <div className="w-24 bg-gray-200 rounded-full h-2 mr-3">
                          <div
                            className="bg-cyan-500 h-2 rounded-full"
                            style={{ width: `${analytics.total_documents ? (count / analytics.total_documents) * 100 : 0}%` }}
                          ></div>
                        </div>
                        <span className="text-sm font-medium text-gray-900">{count}</span>
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            </motion.div>
          )}

          {activeTab === 'comparison' && (
            <motion.div
              key="comparison"
              initial={{ opacity: 0, y: 10 }}
              animate={{ opacity: 1, y: 0 }}
              exit={{ opacity: 0, y: -10 }}
              transition={{ duration: 0.2 }}
            >
              <div className="text-center py-8">
                <ScaleIcon className="w-12 h-12 text-gray-400 mx-auto mb-4" />
                <h4 className="text-lg font-medium text-gray-900 mb-2">Document Comparison</h4>
                <p className="text-gray-500 mb-4">Compare multiple documents to identify differences and similarities</p>
                <button className="inline-flex items-center px-4 py-2 border border-transparent text-sm font-medium rounded text-white bg-cyan-600 hover:bg-cyan-700">
                  Select Documents to Compare
                </button>
              </div>
            </motion.div>
          )}
        </AnimatePresence>
      </div>
    </div>
  );
};

export default DocumentAnalyticsDashboard;