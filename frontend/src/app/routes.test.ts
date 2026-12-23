import { readFileSync } from 'node:fs'
import { join } from 'node:path'

import { isValidElement } from 'react'
import { matchRoutes, type RouteObject } from 'react-router'
import { expect, test } from 'vitest'

import { RequireAdmin } from '@/features/auth/RequireAdmin'

import { routes } from './routes'

function topLevelPaths(items: RouteObject[]): string[] {
  return items.flatMap(({ path, children = [] }) => {
    const segment = path?.split('/')[1]
    return [...(segment ? [segment] : []), ...topLevelPaths(children)]
  })
}

test('Gateway 對每個第一層路徑都回傳 index.html', () => {
  const config = readFileSync(join(process.cwd(), '../infra/gateway/nginx.conf'), 'utf8')
  const [, prefixes] = /location ~ \^\/\(([a-z|]+)\)\(\/\|\$\)/.exec(config) ?? []
  expect(prefixes?.split('|').sort()).toEqual([...new Set(topLevelPaths(routes))].sort())
})

test.each([
  ['/events/new', '/events/new'],
  ['/events/12', '/events/:eventId'],
  ['/events/12/manage', '/events/:eventId/manage'],
])('%s 對應到 %s', (path, expected) => {
  expect(matchRoutes(routes, path)?.at(-1)?.route.path).toBe(expected)
})

/** 各路徑是否位於 `RequireAdmin` 之下。 */
function pathsByAccess(items: RouteObject[], isAdminOnly = false): [string, boolean][] {
  return items.flatMap(({ path, element, children = [] }) => {
    const isGuarded = isAdminOnly || (isValidElement(element) && element.type === RequireAdmin)
    return [
      ...(path ? [[path, isGuarded] satisfies [string, boolean]] : []),
      ...pathsByAccess(children, isGuarded),
    ]
  })
}

test('管理頁面都只限 Admin', () => {
  const paths = pathsByAccess(routes)
  const adminOnly = paths.filter(([, isAdminOnly]) => isAdminOnly).map(([path]) => path)
  expect(adminOnly).toEqual(paths.map(([path]) => path).filter((path) => path.startsWith('/admin')))
  expect(adminOnly).toContain('/admin/orders')
})
