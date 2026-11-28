import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { navigate, PageLink, useNavigationSave, usePagePath } from './navigation'

function Page({ save }: { save?: () => Promise<boolean> }) {
  const path = usePagePath('teacher')
  useNavigationSave(save ?? (() => Promise.resolve(true)), () => false)
  return <><p data-testid="path">{path}</p><PageLink href="/oral-sp/teacher/classes">班级管理</PageLink></>
}
afterEach(cleanup)
describe('page navigation', () => {
  it('restores a deep page on mount and through browser history', async () => {
    window.history.replaceState({}, '', '/oral-sp/teacher/cases/case-1/edit')
    render(<Page />)
    expect(screen.getByTestId('path')).toHaveTextContent('cases/case-1/edit')
    fireEvent.click(screen.getByRole('link', { name: '班级管理' }))
    await waitFor(() => expect(screen.getByTestId('path')).toHaveTextContent('classes'))
    act(() => window.history.back())
    await waitFor(() => expect(screen.getByTestId('path')).toHaveTextContent('cases/case-1/edit'))
    act(() => window.history.forward())
    await waitFor(() => expect(screen.getByTestId('path')).toHaveTextContent('classes'))
  })
  it('waits for autosave and stays on the current page when saving fails', async () => {
    window.history.replaceState({}, '', '/oral-sp/teacher/cases/case-1/edit')
    const save = vi.fn().mockResolvedValue(false)
    render(<Page save={save} />)
    fireEvent.click(screen.getByRole('link', { name: '班级管理' }))
    await waitFor(() => expect(save).toHaveBeenCalledOnce())
    expect(window.location.pathname).toBe('/oral-sp/teacher/cases/case-1/edit')
    save.mockResolvedValue(true)
    await act(async () => navigate('/oral-sp/teacher/classes'))
    await waitFor(() => expect(window.location.pathname).toBe('/oral-sp/teacher/classes'))
  })
})
