import { HashRouter, Navigate, Route, Routes, useLocation, useNavigate } from 'react-router-dom'
import {
  AppstoreOutlined,
  CloudDownloadOutlined,
  GlobalOutlined,
  SettingOutlined,
  ShopOutlined,
  MonitorOutlined,
} from '@ant-design/icons'
import { CurrencyProvider } from './utils/currency'
import ProductLibrary from './pages/ProductLibrary'
import ImportPage from './pages/ImportPage'
import SettingsPage from './pages/SettingsPage'
import SourceMonitorPage from './pages/SourceMonitorPage'
import SuppliersPage from './pages/SuppliersPage'

const MENU_ITEMS = [
  { key: '/library', icon: <AppstoreOutlined />, label: '国内商品库' },
  { key: '/overseas', icon: <GlobalOutlined />, label: '海外商品库' },
  { key: '/import', icon: <CloudDownloadOutlined />, label: '商品导入' },
  { key: '/sources', icon: <MonitorOutlined />, label: '货源监看' },
  { key: '/suppliers', icon: <ShopOutlined />, label: '供应商' },
  { key: '/settings', icon: <SettingOutlined />, label: '设置' },
]

/** 品牌标识（四瓣花朵，与设计规范一致） */
function BrandMark() {
  return (
    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2"
      strokeLinecap="round" strokeLinejoin="round">
      <circle cx="12" cy="12" r="2.5" />
      <ellipse cx="12" cy="5.2" rx="2.6" ry="3.4" />
      <ellipse cx="12" cy="18.8" rx="2.6" ry="3.4" />
      <ellipse cx="5.2" cy="12" rx="3.4" ry="2.6" />
      <ellipse cx="18.8" cy="12" rx="3.4" ry="2.6" />
    </svg>
  )
}

function AppInner() {
  const location = useLocation()
  const navigate = useNavigate()

  return (
    <div className="app">
      <header className="topbar">
        <div className="brand">
          <div className="logo"><BrandMark /></div>
          <div>
            <b>爬货小站</b>
            <small>商品中台</small>
          </div>
        </div>

        <nav className="seg">
          {MENU_ITEMS.map((item) => (
            <button
              key={item.key}
              type="button"
              className={location.pathname === item.key ? 'on' : ''}
              onClick={() => navigate(item.key)}
            >
              {item.icon}
              {item.label}
            </button>
          ))}
        </nav>
      </header>

      {/* 工作区：页面各自决定用 .scroller（居中留白）还是 .scroller.tight（全出血表格） */}
      <main className="workspace">
        <Routes>
          <Route path="/" element={<Navigate to="/library" replace />} />
          <Route path="/library" element={<ProductLibrary key="domestic" library="domestic" />} />
          <Route path="/overseas" element={<ProductLibrary key="overseas" library="overseas" />} />
          <Route path="/import" element={<ImportPage />} />
          <Route path="/sources" element={<SourceMonitorPage />} />
          <Route path="/suppliers" element={<SuppliersPage />} />
          <Route path="/settings" element={<SettingsPage />} />
        </Routes>
      </main>
    </div>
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
