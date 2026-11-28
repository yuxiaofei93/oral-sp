import { cleanup, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { App, PortalApp } from './App'

describe('App', () => {
  afterEach(() => {
    cleanup()
    vi.restoreAllMocks()
    window.history.replaceState({}, '', '/')
  })

  it('uses the student homepage at the root address', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      new Response('{"detail":"not authenticated"}', { status: 403 }),
    )

    render(<App />)

    expect(screen.getByRole('heading', { name: '口腔门诊模拟问诊系统' })).toBeInTheDocument()
    expect(screen.queryByText('面向口腔医学教学的模拟患者问诊与临床思维训练平台。')).not.toBeInTheDocument()
    expect(screen.queryByText('仅用于教学模拟，不用于真实患者诊疗。')).not.toBeInTheDocument()
    await waitFor(() => expect(screen.getByRole('button', { name: '登录' })).toBeInTheDocument())
    expect(screen.queryByRole('heading', { name: '学生登录' })).not.toBeInTheDocument()
    expect(screen.queryByText('STUDENT PORTAL')).not.toBeInTheDocument()
    expect(screen.queryByText('服务已就绪')).not.toBeInTheDocument()
    expect(screen.queryByText('选择您的入口')).not.toBeInTheDocument()
  })

  it('does not use a legacy path to select a portal', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      new Response('{"detail":"not authenticated"}', { status: 403 }),
    )
    window.history.replaceState({}, '', '/teacher/')

    render(<App />)

    expect(screen.getByRole('heading', { name: '口腔门诊模拟问诊系统' })).toBeInTheDocument()
    await waitFor(() => expect(window.location.pathname).toBe('/oral-sp/student/login'))
  })

  it('keeps a protected deep link while asking the student to log in', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      new Response('{"detail":"not authenticated"}', { status: 403 }),
    )
    window.history.replaceState({}, '', '/oral-sp/student/sessions/session-1')
    render(<App />)
    await screen.findByRole('button', { name: '登录' })
    expect(window.location.pathname).toBe('/oral-sp/student/sessions/session-1')
  })

  it('renders the page when the account service is unavailable', async () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation((input) => {
      const url = String(input)
      if (url.endsWith('/me/')) return Promise.reject(new Error('network unavailable'))
      return Promise.reject(new Error(`unexpected request: ${url}`))
    })

    render(<App />)

    expect(screen.getByRole('heading', { name: '口腔门诊模拟问诊系统' })).toBeInTheDocument()
    await waitFor(() => expect(screen.getByText('暂时无法读取登录状态。')).toBeInTheDocument())
  })

  it('renders an independent teacher login page', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      new Response('{"detail":"not authenticated"}', { status: 403 }),
    )

    const { unmount } = render(<PortalApp portal="teacher" />)
    expect(screen.getByRole('heading', { name: '口腔模拟问诊系统管理后台' })).toBeInTheDocument()
    expect(screen.queryByText('口腔医学模拟问诊的病例、班级与教学任务管理平台。')).not.toBeInTheDocument()
    await waitFor(() => expect(screen.getByRole('button', { name: '登录' })).toBeInTheDocument())
    expect(screen.queryByRole('heading', { name: '教师登录' })).not.toBeInTheDocument()
    expect(screen.queryByText('请使用已由管理员授权的教师或管理员账号登录。')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: '登录' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '学生注册' })).not.toBeInTheDocument()
    unmount()
  })
})
