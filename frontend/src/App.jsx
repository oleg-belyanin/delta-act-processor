import { Routes, Route, Navigate } from 'react-router'
import { useAuth } from './contexts/AuthContext'
import Layout from './components/Layout'
import LoginPage from './pages/LoginPage'
import Dashboard from './pages/Dashboard'
import ActsTable from './pages/ActsTable'
import ActDetail from './pages/ActDetail'
import GlobalAnalytics from './pages/GlobalAnalytics'
import EngineerAnalytics from './pages/EngineerAnalytics'
import SettingsPage from './pages/SettingsPage'
import ErrorsPage from './pages/ErrorsPage'
import AuditPage from './pages/AuditPage'
import FinetuningPanel from './pages/FinetuningPanel'
import LabelingPage from './pages/LabelingPage'
import ProtectedRoute from './components/ProtectedRoute'

export default function App() {
  const { user } = useAuth()

  if (!user) {
    return <LoginPage />
  }

  return (
    <Layout>
      <Routes>
        <Route path="/" element={<Dashboard />} />
        <Route path="/acts" element={<ProtectedRoute roles={['admin', 'operator']}><ActsTable /></ProtectedRoute>} />
        <Route path="/acts/:id" element={<ProtectedRoute roles={['admin', 'operator']}><ActDetail /></ProtectedRoute>} />
        <Route path="/analytics" element={<ProtectedRoute roles={['admin', 'manager']}><GlobalAnalytics /></ProtectedRoute>} />
        <Route path="/engineers/:id" element={<ProtectedRoute roles={['admin', 'manager']}><EngineerAnalytics /></ProtectedRoute>} />
        <Route path="/settings" element={<ProtectedRoute roles={['admin']}><SettingsPage /></ProtectedRoute>} />
        <Route path="/finetuning" element={<ProtectedRoute roles={['admin']}><FinetuningPanel /></ProtectedRoute>} />
        <Route path="/labeling" element={<ProtectedRoute roles={['admin']}><LabelingPage /></ProtectedRoute>} />
        <Route path="/errors" element={<ProtectedRoute roles={['admin', 'operator']}><ErrorsPage /></ProtectedRoute>} />
        <Route path="/audit" element={<ProtectedRoute roles={['admin']}><AuditPage /></ProtectedRoute>} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
    </Layout>
  )
}
