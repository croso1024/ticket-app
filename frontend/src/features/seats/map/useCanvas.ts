import { useEffect, type RefObject } from 'react'

/** 依螢幕的像素密度設定 Canvas，並於下一個畫面更新時繪製。 */
export function useCanvas(
  ref: RefObject<HTMLCanvasElement | null>,
  width: number,
  height: number,
  draw: (ctx: CanvasRenderingContext2D) => void,
): void {
  useEffect(() => {
    // 同一個畫面更新內多次改變時只繪製一次
    const frame = requestAnimationFrame(() => {
      const canvas = ref.current
      const ctx = canvas?.getContext('2d')
      if (!canvas || !ctx) return
      const ratio = window.devicePixelRatio || 1
      const [pixelWidth, pixelHeight] = [Math.round(width * ratio), Math.round(height * ratio)]
      // 設定大小會清空內容並重新配置記憶體，因此只在改變時執行
      if (canvas.width !== pixelWidth || canvas.height !== pixelHeight) {
        canvas.width = pixelWidth
        canvas.height = pixelHeight
      }
      ctx.setTransform(ratio, 0, 0, ratio, 0, 0)
      draw(ctx)
    })
    return () => cancelAnimationFrame(frame)
  }, [ref, width, height, draw])
}
