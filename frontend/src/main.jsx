import React from 'react'
import ReactDOM from 'react-dom/client'
import App from './App.jsx'
import DriverApp from './DriverApp.jsx'
import './index.css'

// Basit routing: /driver path'i varsa DriverApp, yoksa ana App
const isDriver = window.location.pathname.startsWith('/driver')

ReactDOM.createRoot(document.getElementById('root')).render(
  <React.StrictMode>
    {isDriver ? <DriverApp /> : <App />}
  </React.StrictMode>
)
