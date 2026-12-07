import React from 'react'
import ReactDOM from 'react-dom/client'
import { Capacitor } from '@capacitor/core'
import App from './App.jsx'
import DriverApp from './DriverApp.jsx'
import InstallPage from './InstallPage.jsx'
import './index.css'

const pathname = window.location.pathname
const isNativeApp = (() => {
  try {
    return Capacitor.isNativePlatform()
  } catch {
    return false
  }
})()
const isInstall = !isNativeApp && (pathname.startsWith('/kurulum') || pathname.startsWith('/install'))
const isDriver = isNativeApp || pathname.startsWith('/driver')

ReactDOM.createRoot(document.getElementById('root')).render(
  <React.StrictMode>
    {isInstall ? <InstallPage /> : isDriver ? <DriverApp /> : <App />}
  </React.StrictMode>
)
