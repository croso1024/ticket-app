import { createContext, type RefObject } from 'react'

/** 確認後才執行 `leave`。失敗時會留在此頁，因此必須回報結果。 */
export type ConfirmLeave = (leave: () => Promise<unknown>) => void

/**
 * 目前的頁面若有會遺失的內容，則為詢問的方式，否則為 `null`。
 *
 * 換頁由 router 攔截。登出必須在送出請求之前詢問，否則選擇留下時，憑證已經失效而無法儲存。
 */
export const ConfirmLeaveContext = createContext<RefObject<ConfirmLeave | null>>({ current: null })
