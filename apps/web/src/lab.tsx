import { createRoot } from 'react-dom/client'
import { LabHome } from './state/LabHome'
import './styles/lab.css'

createRoot(document.getElementById('root')!).render(<LabHome />)
