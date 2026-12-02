import './styles.css' // first, so the styles of each feature can override it
import React from 'react'
import ReactDOM from 'react-dom/client'
import App from './App'
import { WorkbenchProvider } from './features/workbench'

ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode><WorkbenchProvider><App /></WorkbenchProvider></React.StrictMode>,
)
