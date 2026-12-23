import { expect, test } from 'vitest'

import { ApiError, NETWORK_ERROR, TIMEOUT } from '@/api/errors'

import { describeError } from './messages'

const FALLBACK = describeError(new ApiError('internal_error'))

test.each([
  'invalid_credentials',
  'account_disabled',
  'email_already_registered',
  'unauthenticated',
  'forbidden',
  'cannot_modify_self',
  'not_found',
  'validation_failed',
  'version_conflict',
  'import_in_progress',
  'event_has_no_seats',
  'event_has_orders',
  'file_too_large',
  'event_already_published',
  'zone_has_seats',
  'sale_period_ended',
  'too_many_uploads',
  'too_many_exports',
  'job_not_ready',
  'export_expired',
  'service_unavailable',
  NETWORK_ERROR,
  TIMEOUT,
])('%s 有自己的說明', (code) => {
  expect(describeError(new ApiError(code)).title).not.toBe(FALLBACK.title)
})

test.each(['something_new', 'bad_request', 'method_not_allowed', 'toString', '__proto__'])(
  '沒有對應說明的 %s 視為系統錯誤，並附上編號',
  (code) => {
    expect(describeError(new ApiError(code))).toEqual(FALLBACK)
    expect(FALLBACK.showRequestId).toBe(true)
  },
)

test('不是由 API 產生的錯誤也有說明', () => {
  expect(describeError(new TypeError('x'))).toEqual(FALLBACK)
})
