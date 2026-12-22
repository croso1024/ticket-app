interface ImportMetaEnv {
  /** 以逗號分隔要使用 mock 的領域，例如 `events,seats,orders`。未列出的使用真正的 API。 */
  readonly VITE_MOCK?: string
}
