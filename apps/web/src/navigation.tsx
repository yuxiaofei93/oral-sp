import { type AnchorHTMLAttributes, useEffect, useSyncExternalStore } from 'react'
import type { Portal } from './portal'

const listeners = new Set<() => void>()
const saves = new Set<() => Promise<boolean>>()
let displayedPath = window.location.pathname
let displayedUrl = window.location.pathname + window.location.search + window.location.hash
let transitioning = false

function publish() {
  displayedPath = window.location.pathname
  displayedUrl = displayedPath + window.location.search + window.location.hash
  listeners.forEach((callback) => callback())
}
function subscribe(callback: () => void) {
  if (!listeners.size) {
    displayedPath = window.location.pathname
    displayedUrl = displayedPath + window.location.search + window.location.hash
  }
  listeners.add(callback)
  return () => { listeners.delete(callback) }
}
function snapshot() {
  return listeners.size ? displayedPath : window.location.pathname
}
export async function savePendingChanges() {
  const results = await Promise.all([...saves].map((save) => save().catch(() => false)))
  return results.every(Boolean)
}
window.addEventListener('popstate', () => {
  if (!saves.size) { publish(); return }
  const target = window.location.pathname + window.location.search + window.location.hash
  // Keep the current page visible until its autosave completes.
  window.history.replaceState({}, '', displayedUrl)
  if (transitioning) return
  transitioning = true
  void savePendingChanges().then((success) => {
    if (success) { window.history.replaceState({}, '', target); publish() }
  }).finally(() => { transitioning = false })
})

export function useNavigationSave(save: () => Promise<boolean>, dirty: () => boolean) {
  useEffect(() => {
    saves.add(save)
    const beforeUnload = (event: BeforeUnloadEvent) => {
      if (dirty()) { event.preventDefault(); event.returnValue = '' }
    }
    window.addEventListener('beforeunload', beforeUnload)
    return () => {
      saves.delete(save)
      window.removeEventListener('beforeunload', beforeUnload)
    }
  }, [save, dirty])
}

export function pageUrl(portal: Portal, page = '') {
  return `/oral-sp/${portal}/${page}`
}

export function navigate(url: string, replace = false) {
  if (window.location.pathname + window.location.search === url || transitioning) return
  const commit = () => {
    window.history[replace ? 'replaceState' : 'pushState']({}, '', url)
    publish()
  }
  if (!saves.size) { commit(); return }
  transitioning = true
  void savePendingChanges().then((success) => { if (success) commit() })
    .finally(() => { transitioning = false })
}

export function usePagePath(portal: Portal) {
  const pathname = useSyncExternalStore(subscribe, snapshot)
  const base = pageUrl(portal)
  return pathname.startsWith(base) ? pathname.slice(base.length).replace(/\/+$/, '') : ''
}

export function PageLink({ href = '', onClick, ...props }: AnchorHTMLAttributes<HTMLAnchorElement>) {
  return <a {...props} href={href} onClick={(event) => {
    onClick?.(event)
    if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey || props.target || props.download) return
    event.preventDefault()
    navigate(href)
  }} />
}

export function PageNotFound({ portal }: { portal: Portal }) {
  return <section className="teacher-workspace"><h2>页面不存在或无权访问</h2><PageLink href={pageUrl(portal, portal === 'teacher' ? 'cases' : 'assignments')}>返回工作区</PageLink></section>
}
