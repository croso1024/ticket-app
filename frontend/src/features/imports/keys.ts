/** 同一個活動的匯入紀錄與結果。獨立成檔，活動的操作才能使其失效而不互相引用。 */
export const importsKey = (eventId: number) => ['imports', eventId] as const
export const importListKey = (eventId: number) => [...importsKey(eventId), 'list'] as const

/** 上傳中。離開頁面會中斷上傳，因此管理頁也需要知道。 */
export const uploadKey = (eventId: number) => ['imports', 'upload', eventId] as const
