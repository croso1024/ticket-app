import { expect, test } from 'vitest'

import { COLUMN_LABEL_HEIGHT, createGrid, labelStep, measureMap, seatAt, type ZoneLayout } from './geometry'

let nextId = 1
const zone = (rows: Record<string, number[]>): ZoneLayout => ({
  zone_code: 'A',
  rows: Object.entries(rows).map(([row_label, numbers]) => ({
    row_label,
    seats: numbers.map((seat_number) => ({ seat_id: nextId++, seat_number })),
  })),
})
const range = (from: number, to: number) => Array.from({ length: to - from + 1 }, (_, i) => from + i)

test('較短的排依號碼對齊，保留空位', () => {
  const grid = createGrid(zone({ VIP: [3, 4], B: [1, 2, 3, 4, 5] }))
  expect(grid.rowLabels).toEqual(['VIP', 'B'])
  expect(grid.columnLabels).toEqual([1, 2, 3, 4, 5])
  expect(grid.rows[0]?.map((cell) => cell.column)).toEqual([2, 3])
})

test('號碼不連續時不留下整欄的空白', () => {
  const grid = createGrid(zone({ a: [101, 103, 105], b: [101, 105] }))
  expect(grid.columnLabels).toEqual([101, 103, 105])
  expect(grid.rows[1]?.map((cell) => cell.column)).toEqual([0, 2])
})

test('各排的號碼完全不同時改為置中，且不顯示欄的標題', () => {
  const grid = createGrid(zone({ a: range(1, 40), b: range(41, 60), c: range(61, 100) }))
  expect([grid.columnCount, grid.columnLabels]).toEqual([40, null])
  expect(grid.rows[1]?.[0]?.column).toBe(10)
})

test('每個座位的中心都能點選到自己，空位則沒有座位', () => {
  const grid = createGrid(zone({ '1': range(11, 50), '2': [1, 7, 60], '3': range(1, 60) }))
  for (const width of [400, 1012, 1400]) {
    const size = measureMap(grid, width)
    const center = (row: number, column: number): [number, number] => [
      size.left + (column + 0.5) * size.pitch,
      COLUMN_LABEL_HEIGHT + (row + 0.5) * size.pitch,
    ]
    for (const cell of grid.rows.flat()) {
      expect(seatAt(grid, size, ...center(cell.row, cell.column))).toBe(cell)
    }
    expect(seatAt(grid, size, ...center(0, 0))).toBeNull()
    expect(seatAt(grid, size, 5, 5)).toBeNull()
    expect(seatAt(grid, size, size.left + 5, size.height)).toBeNull()
  }
})

test('座位的大小有上下限，放不下時改為捲動', () => {
  const small = measureMap(createGrid(zone({ '1': range(1, 5) })), 1000)
  expect([small.pitch, small.width]).toEqual([24, 1000])
  const large = measureMap(createGrid(zone({ '1': range(1, 200) })), 1000)
  expect(large.pitch).toBe(14)
  expect(large.width).toBeGreaterThan(2800)
})

test('欄的標題不重疊', () => {
  expect(labelStep(range(1, 40), 24)).toBe(1)
  expect(labelStep(range(1, 60), 16)).toBe(2)
  expect(labelStep(range(1001, 1100), 14)).toBe(5)
})

test('沒有座位的區域不會出錯', () => {
  const grid = createGrid(zone({}))
  expect(seatAt(grid, measureMap(grid, 0), 10, 10)).toBeNull()
})
