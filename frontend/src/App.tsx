import { HashRouter, Navigate, Route, Routes, useLocation, useNavigate } from 'react-router-dom'
import { Layout, Menu } from 'antd'
import {
  AppstoreOutlined,
  CloudDownloadOutlined,
  GlobalOutlined,
  SettingOutlined,
} from '@ant-design/icons'
import { CurrencyProvider } from './utils/currency'
import ProductLibrary from './pages/ProductLibrary'
import ImportPage from './pages/ImportPage'
import SettingsPage from './pages/SettingsPage'

const MENU_ITEMS = [
  { key: '/library', icon: <AppstoreOutlined />, label: '国内商品库' },
  { key: '/overseas', icon: <GlobalOutlined />, label: '海外商品库' },
  { key: '/import', icon: <CloudDownloadOutlined />, label: '商品导入' },
  { key: '/settings', icon: <SettingOutlined />, label: '设置' },
]

function AppInner() {
  const location = useLocation()
  const navigate = useNavigate()
  return (
    <Layout style={{ height: '100vh' }}>
      <Layout.Header style={{ display: 'flex', alignItems: 'center', padding: '0 24px' }}>
        <div style={{ color: '#fff', fontWeight: 700, fontSize: 16, marginRight: 32 }}>
          爬货小站
        </div>
        <Menu
          theme="dark"
          mode="horizontal"
          selectedKeys={[location.pathname]}
          onClick={(e) => navigate(e.key)}
          items={MENU_ITEMS}
          style={{ flex: 1, minWidth: 0 }}
        />
      </Layout.Header>
      <Layout.Content style={{ overflow: 'auto', padding: 12 }}>
        <Routes>
          <Route path="/" element={<Navigate to="/library" replace />} />
          <Route path="/library" element={<ProductLibrary key="domestic" library="domestic" />} />
          <Route path="/overseas" element={<ProductLibrary key="overseas" library="overseas" />} />
          <Route path="/import" element={<ImportPage />} />
          <Route path="/settings" element={<SettingsPage />} />
        </Routes>
      </Layout.Content>
    </Layout>
  )
}

export default function App() {
  return (
    <CurrencyProvider>
      <HashRouter>
        <AppInner />
      </HashRouter>
    </CurrencyProvider>
  )
}
