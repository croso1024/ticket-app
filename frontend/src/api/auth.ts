import { request } from './client'
import type { User } from './types'

export interface Credentials {
  email: string
  password: string
}

export const getMe = (signal?: AbortSignal) => request<User>('GET', '/auth/me', { signal })
export const logIn = (body: Credentials) => request<User>('POST', '/auth/login', { body })
export const register = (body: Credentials) => request<User>('POST', '/auth/register', { body })
export const logOut = () => request<undefined>('POST', '/auth/logout')
