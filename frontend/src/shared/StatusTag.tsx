import type { ReactNode } from 'react'

import styles from './StatusTag.module.css'

export type TagColor = 'blue' | 'red' | 'green' | 'orange' | 'grey'

export function StatusTag({ color, children }: { color: TagColor; children: ReactNode }) {
  return <span className={`${styles.tag} ${styles[color]}`}>{children}</span>
}
