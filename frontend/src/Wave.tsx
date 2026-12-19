import { useEffect, useRef } from 'react'
import { useReducedMotion } from 'motion/react'

export default function Wave() {
  const ref = useRef<HTMLCanvasElement>(null)
  const reduce = useReducedMotion()
  useEffect(() => {
    const el = ref.current!,
      ctx = el.getContext('2d')
    if (!ctx) return
    const c = ctx
    let w = 0,
      h = 0,
      frame = 0,
      visible = false,
      x = 0.5,
      y = 0.5,
      dx = 0.5,
      dy = 0.5,
      last = -100
    const pointer = (e: PointerEvent) => {
      x = e.clientX / innerWidth
      y = e.clientY / innerHeight
    }
    const { sin, cos, PI } = Math
    function paint(now: number) {
      const t = reduce ? 0 : now * 0.00035
      dx += (x - dx) * 0.055
      dy += (y - dy) * 0.055
      c.clearRect(0, 0, w, h)
      c.globalCompositeOperation = 'lighter'
      const mobile = w < 700
      const rows = mobile ? 28 : 68
      const columns = Math.floor(w / (mobile ? 3 : 4))
      for (let j = 0; j < rows; j++) {
        const v = j / rows,
          phase = v * PI
        const bright = (1 + cos(phase * 6 + t)) * 0.5
        c.fillStyle =
          'rgba(255,' +
          (60 + 55 * bright) +
          ',10,' +
          (0.26 + 0.5 * bright) +
          ')'
        c.beginPath()
        for (let i = 0; i <= columns; i++) {
          const u = (i + v * 0.7) / columns
          const side = Math.abs(2 * u - 1)
          const a = u * PI * 3.4 + t * 0.65 + phase * 0.88
          const envelope = mobile ? 0.45 : 1
          const base = 0.84 - 0.33 * side ** 1.8 * envelope
          const f =
            sin(a) * 0.118 +
            cos(15 * u - phase * 0.9 - t * 0.6) * 0.052 +
            sin(7 * u + phase * 1.5 + t) * 0.07
          const py =
            h *
              (base +
                envelope *
                  (f +
                    (v - 0.5) * 0.14 +
                    (dy - 0.5) * 0.095 * cos(u * 5 - dx * 5))) +
            (!reduce ? Math.sin(window.scrollY * 0.002) * 18 : 0)
          const px = u * w
          const r = (0.55 + bright * 0.8 + v * 0.65) * (mobile ? 0.72 : 1)
          c.rect(px, py, r, r)
        }
        c.fill()
      }
      let seed = 42
      function rand() {
        seed = (seed * 16807) % 2147483647
        return seed / 2147483647
      }
      for (let i = 0; i < (mobile ? 300 : 1350); i++) {
        const u = rand(),
          v = rand(),
          r = rand() ** 5 * 1.7 + 0.45
        c.fillStyle = 'rgba(255,90,12,' + rand() * 0.72 + ')'
        c.fillRect(
          u * w,
          h * (v * 0.86 + 0.24 - 0.19 * Math.abs(2 * u - 1)) +
            sin(t * 2 + i) * 11,
          r,
          r,
        )
      }
    }
    function tick(now: number) {
      if (now - last > (w < 700 ? 60 : 32)) {
        paint(now)
        last = now
      }
      frame = requestAnimationFrame(tick)
    }
    const size = new ResizeObserver(() => {
      const scale = Math.min(devicePixelRatio, 1.5)
      w = el.clientWidth
      h = el.clientHeight
      el.width = w * scale
      el.height = h * scale
      c.setTransform(scale, 0, 0, scale, 0, 0)
      paint(performance.now())
    })
    const observer = new IntersectionObserver(([entry]) => {
      visible = entry.isIntersecting
      cancelAnimationFrame(frame)
      if (visible && !reduce) frame = requestAnimationFrame(tick)
    })
    size.observe(el)
    observer.observe(el)
    if (!reduce) window.addEventListener('pointermove', pointer)
    return () => {
      cancelAnimationFrame(frame)
      observer.disconnect()
      size.disconnect()
      window.removeEventListener('pointermove', pointer)
    }
  }, [reduce])
  return <canvas className="wave" aria-hidden ref={ref} />
}
