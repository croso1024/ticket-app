import { expect, test } from 'vitest'

import { safeReturnTo } from './navigation'

test.each([
  ['/events/3?zone=A', '/events/3?zone=A'],
  [null, '/events'],
  ['', '/events'],
  ['https://evil.example/x', '/events'],
  ['//evil.example/x', '/events'],
  ['/\\evil.example', '/events'],
  ['/\t/evil.example', '/events'],
  ['/.//evil.example/x', '/events'],
  ['/..//evil.example', '/events'],
  ['javascript:alert(1)', '/events'],
  ['events', '/events'],
])('登入後只回到站內的路徑：%s', (value, expected) => {
  expect(safeReturnTo(value)).toBe(expected)
})
