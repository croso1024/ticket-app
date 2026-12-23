import type { ThemeConfig } from 'antd'

/** 配色取自設計稿。使用系統字型，不從網路載入，離線時版面才不會改變。 */
export const theme: ThemeConfig = {
  token: {
    colorPrimary: '#1D5FD1',
    colorLink: '#1D5FD1',
    colorError: '#C4210F',
    colorSuccess: '#1B7A43',
    colorText: '#14171F',
    colorTextSecondary: '#555D6B',
    // 預設的停用與提示文字對比不足
    colorTextDisabled: '#555D6B',
    colorTextPlaceholder: '#6B7280',
    colorBgContainerDisabled: '#E1E5EB',
    colorBorder: '#B9C0CB',
    colorBorderSecondary: '#DDE1E8',
    colorBgLayout: '#F3F5F7',
    borderRadius: 6,
    controlHeight: 40,
    controlHeightLG: 48,
    fontFamily: "'PingFang TC', 'Microsoft JhengHei', 'Noto Sans TC', system-ui, sans-serif",
  },
  components: {
    // 預設與頁面的底色相同，看不出範圍
    Segmented: { trackBg: '#E1E5EB', itemColor: '#14171F' },
  },
}
