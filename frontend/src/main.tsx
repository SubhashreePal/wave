import { createRoot } from 'react-dom/client'
import {
  BrowserRouter,
  Routes,
  Route,
  Link,
  useLocation,
} from 'react-router-dom'
import { MotionConfig, motion } from 'motion/react'
import { lazy, Suspense, useEffect } from 'react'
import '@fontsource-variable/inter/index.css'
import '@fontsource-variable/space-grotesk/index.css'
import '@fontsource-variable/jetbrains-mono/index.css'
import './style.css'
import Landing from './Landing'
import { Demo } from './Demo'
const Workspace = lazy(() => import('./Workspace'))
function Pages() {
  const { pathname } = useLocation()
  useEffect(() => {
    window.scrollTo(0, 0)
  }, [pathname])
  return (
    <motion.div
      key={pathname}
      initial={{ opacity: 0.5 }}
      animate={{ opacity: 1 }}
      transition={{ duration: 0.2 }}
    >
      <Routes>
        <Route path="/" element={<Landing />} />
        <Route path="/demo" element={<Demo />} />
        <Route
          path="/app"
          element={
            <Suspense fallback={<div className="skeleton" />}>
              <Workspace />
            </Suspense>
          }
        />
        <Route path="*" element={<Link to="/">Return to WAVE</Link>} />
      </Routes>
    </motion.div>
  )
}
createRoot(document.getElementById('root')!).render(
  <BrowserRouter>
    <MotionConfig reducedMotion="user">
      <Pages />
    </MotionConfig>
  </BrowserRouter>,
)
