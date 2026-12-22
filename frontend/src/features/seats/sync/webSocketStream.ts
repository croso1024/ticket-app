import type { StreamHandlers } from './seatSync'

export function connectWebSocket(url: string, handlers: StreamHandlers): () => void {
  const socket = new WebSocket(url)
  socket.onopen = () => handlers.onOpen()
  socket.onmessage = (event) => handlers.onMessage(event.data)
  // 連線失敗時也會觸發 close，因此不需處理 error
  socket.onclose = (event) => handlers.onClose(event.code)
  return () => socket.close()
}
