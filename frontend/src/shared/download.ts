/**
 * 由瀏覽器下載檔案，不讀進記憶體（U24）。可在非同步的檢查之後呼叫：不開新視窗，因此不會被視為彈出視窗。
 *
 * 必須有 `download`，否則後端回覆錯誤時，整個頁面會變成 JSON。檔名仍以回應的 Content-Disposition 為準。
 */
export function startDownload(url: URL): void {
  const link = document.createElement('a')
  link.href = url.href
  link.download = ''
  document.body.append(link)
  link.click()
  link.remove()
}
