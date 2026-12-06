import { useEffect, useRef } from 'react'

/** Draw a contour map for the workspace banner at the canvas's actual resolution. */
export function WorkspaceMap() {
  const canvasRef = useRef<HTMLCanvasElement>(null)

  useEffect(() => {
    const canvas = canvasRef.current
    const context = canvas?.getContext('2d')
    if (!canvas || !context) return

    const draw = () => {
      const { width, height } = canvas.getBoundingClientRect()
      if (!width || !height) return
      const dpr = Math.min(window.devicePixelRatio || 1, 2)
      canvas.width = Math.round(width * dpr)
      canvas.height = Math.round(height * dpr)
      context.scale(dpr, dpr)

      const originX = width * .64
      const originY = height * .56
      const step = width > 450 ? 19 : 16
      context.fillStyle = 'rgba(163, 199, 115, .17)'
      for (let x = ((width / 2) % step) | 0; x < width; x += step) {
        for (let y = 9; y < height; y += step) {
          if (Math.hypot((x - originX) * .66, y - originY) > height * 1.4) continue
          context.fillRect(x, y, 1.2, 1.2)
        }
      }

      const ringScale = Math.min(width / 480, height / 210)
      for (let ring = 0; ring < 23; ring++) {
        const radius = (13 + ring * 10.5) * ringScale
        context.beginPath()
        for (let index = 0; index <= 170; index++) {
          const angle = index * Math.PI * 2 / 170
          const wave = 1 + .16 * Math.sin(angle * 3 + ring * .04)
            + .08 * Math.sin(angle * 5 - ring * .09) + .16 * Math.cos(angle - 1.75)
          const x = originX + Math.cos(angle) * radius * wave * 1.24 + ring * 3.5
          const y = originY + Math.sin(angle) * radius * wave * .72 - ring * 1.45
          if (index === 0) context.moveTo(x, y)
          else context.lineTo(x, y)
        }
        context.strokeStyle = `rgba(167, 219, 102, ${.41 - ring * .012})`
        context.lineWidth = ring % 6 === 0 ? 1.1 : .7
        context.stroke()
      }

      const nodes = [
        { x: originX - 67 * ringScale, y: originY - 32 * ringScale, radius: 3 },
        { x: originX + 46 * ringScale, y: originY + 28 * ringScale, radius: 2.5 },
        { x: originX + 113 * ringScale, y: originY - 42 * ringScale, radius: 3 },
        { x: originX - 149 * ringScale, y: originY + 31 * ringScale, radius: 2 },
      ]
      context.strokeStyle = 'rgba(194, 241, 128, .39)'
      context.setLineDash([3, 4])
      context.beginPath()
      for (const node of nodes) {
        context.moveTo(originX, originY)
        context.lineTo(node.x, node.y)
      }
      context.stroke()
      context.setLineDash([])
      for (const node of [{ x: originX, y: originY, radius: 3.7 }, ...nodes]) {
        context.beginPath()
        context.arc(node.x, node.y, node.radius + 3, 0, Math.PI * 2)
        context.stroke()
        context.beginPath()
        context.arc(node.x, node.y, node.radius, 0, Math.PI * 2)
        context.fillStyle = '#c6f36b'
        context.fill()
      }
    }

    const resize = new ResizeObserver(draw)
    resize.observe(canvas)
    draw()
    return () => resize.disconnect()
  }, [])

  return <canvas className="workspace-map" ref={canvasRef} aria-hidden="true" />
}
