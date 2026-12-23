export const DEFAULT_TIMEZONE = 'Asia/Taipei'

/** Chrome 仍列出改名前的名稱，後端只接受目前的名稱。沒有轉換時，印度、越南與烏克蘭等時區都無法使用。 */
const RENAMED: Record<string, string> = {
  'Africa/Asmera': 'Africa/Asmara',
  'America/Buenos_Aires': 'America/Argentina/Buenos_Aires',
  'America/Catamarca': 'America/Argentina/Catamarca',
  'America/Cordoba': 'America/Argentina/Cordoba',
  'America/Godthab': 'America/Nuuk',
  'America/Indianapolis': 'America/Indiana/Indianapolis',
  'America/Jujuy': 'America/Argentina/Jujuy',
  'America/Louisville': 'America/Kentucky/Louisville',
  'America/Mendoza': 'America/Argentina/Mendoza',
  'Asia/Calcutta': 'Asia/Kolkata',
  'Asia/Katmandu': 'Asia/Kathmandu',
  'Asia/Rangoon': 'Asia/Yangon',
  'Asia/Saigon': 'Asia/Ho_Chi_Minh',
  'Atlantic/Faeroe': 'Atlantic/Faroe',
  'Europe/Kiev': 'Europe/Kyiv',
  'Pacific/Enderbury': 'Pacific/Kanton',
  'Pacific/Ponape': 'Pacific/Pohnpei',
  'Pacific/Truk': 'Pacific/Chuuk',
}

/** 常用的排在最前面，其餘依名稱排序。瀏覽器的清單不一定包含 UTC。 */
export const TIMEZONES = [
  ...new Set([
    DEFAULT_TIMEZONE,
    'UTC',
    ...Intl.supportedValuesOf('timeZone')
      .map((name) => RENAMED[name] ?? name)
      .sort(),
  ]),
]
