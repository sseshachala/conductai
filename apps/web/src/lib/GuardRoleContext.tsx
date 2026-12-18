"use client"

import { apiUrl } from "@/lib/auth/runtime"


import { createContext, useContext, useState, useEffect, useCallback, type ReactNode } from "react"
import { useAuth, useUser } from "@/lib/auth/client"
import { useWorkspace } from "./WorkspaceContext"
import { cachedGet } from "./api/sharedCache"

export type GuardRole = "admin" | "security" | "developer" | "viewer"

export interface GuardPermissions {
  canEditPolicies:    boolean
  canPublishPolicies: boolean
  canEditSettings:    boolean
  canEditBudgets:     boolean
  canViewAllActivity: boolean
  canViewAllSpend:    boolean
  canViewOwnSpend:    boolean
  canExportActivity:  boolean
  canDecideApprovals: boolean
}

export const VIEWER_PERMISSIONS: GuardPermissions = {
  canEditPolicies:    false,
  canPublishPolicies: false,
  canEditSettings:    false,
  canEditBudgets:     false,
  canViewAllActivity: false,
  canViewAllSpend:    false,
  canViewOwnSpend:    false,
  canExportActivity:  false,
  canDecideApprovals: false,
}

export const ADMIN_PERMISSIONS: GuardPermissions = {
  canEditPolicies:    true,
  canPublishPolicies: true,
  canEditSettings:    true,
  canEditBudgets:     true,
  canViewAllActivity: true,
  canViewAllSpend:    true,
  canViewOwnSpend:    true,
  canExportActivity:  true,
  canDecideApprovals: true,
}

export function permissionsFromList(perms: string[]): GuardPermissions {
  const has = (p: string) => perms.includes(p)
  return {
    canEditPolicies:    has("guard.policies.edit"),
    canPublishPolicies: has("guard.policies.publish"),
    canEditSettings:    has("guard.settings.edit"),
    canEditBudgets:     has("guard.spend.budgets.edit"),
    canViewAllActivity: has("guard.activity.view_all"),
    canViewAllSpend:    has("guard.spend.view_all"),
    canViewOwnSpend:    has("guard.spend.view_own"),
    canExportActivity:  has("guard.activity.export"),
    canDecideApprovals: has("platform.approvals.decide"),
  }
}

interface GuardRoleState {
  role: GuardRole | null
  permissions: GuardPermissions
  loading: boolean
  /** True when the permissions fetch failed after retries. Permissions stay VIEWER (fail closed). */
  error: boolean
  /** Re-run the permissions fetch (used by the "Retry" button). */
  refetch: () => void
}

const noop = () => {}

const GuardRoleContext = createContext<GuardRoleState>({
  role: null,
  permissions: VIEWER_PERMISSIONS,
  loading: true,
  error: false,
  refetch: noop,
})

/** Waits between attempts: 3 attempts over roughly 10 s. */
export const PERMISSIONS_RETRY_DELAYS_MS = [3000, 7000]
const PERMISSIONS_TIMEOUT_MS = 8000
const PERMISSIONS_TTL_MS = 30_000

class PermissionsHttpError extends Error {
  constructor(readonly status: number) { super(`permissions ${status}`) }
}

/** Timeouts, network errors and 5xx/408/429 are transient; other 4xx (401/403...) are not. */
function isTransient(err: unknown): boolean {
  if (err instanceof PermissionsHttpError) {
    return err.status >= 500 || err.status === 408 || err.status === 429
  }
  return true
}

type PermissionsPayload = { role: string; permissions: string[] }

async function fetchPermissionsWithRetry(
  url: string,
  token: string,
  isCancelled: () => boolean,
): Promise<PermissionsPayload> {
  for (let attempt = 0; ; attempt++) {
    try {
      // cachedGet never caches a rejected load, so each attempt really refetches.
      return await cachedGet(url, async () => {
        const controller = new AbortController()
        const timeout = setTimeout(() => controller.abort(), PERMISSIONS_TIMEOUT_MS)
        try {
          const res = await fetch(url, { headers: { Authorization: `Bearer ${token}` }, signal: controller.signal })
          if (!res.ok) throw new PermissionsHttpError(res.status)
          return (await res.json()) as PermissionsPayload
        } finally {
          clearTimeout(timeout)
        }
      }, PERMISSIONS_TTL_MS)
    } catch (err) {
      const delay = PERMISSIONS_RETRY_DELAYS_MS[attempt]
      if (delay === undefined || !isTransient(err) || isCancelled()) throw err
      await new Promise(resolve => setTimeout(resolve, delay))
      if (isCancelled()) throw err
    }
  }
}

// Only mount this inside ClerkProvider (i.e. AppShellInnerWithAuth)
export function GuardRoleClerkProvider({ children }: { children: ReactNode }) {
  const { getToken, isLoaded, isSignedIn } = useAuth()
  const { user } = useUser()
  const { activeWorkspace } = useWorkspace()
  const workspaceId = activeWorkspace?.id ?? null
  const email = user?.primaryEmailAddress?.emailAddress ?? null

  const [role, setRole] = useState<GuardRole | null>(null)
  const [permissions, setPermissions] = useState<GuardPermissions>(VIEWER_PERMISSIONS)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(false)
  const [reloadKey, setReloadKey] = useState(0)
  const refetch = useCallback(() => setReloadKey(k => k + 1), [])

  useEffect(() => {
    if (!workspaceId || !isLoaded || !isSignedIn) { setLoading(false); return }
    let cancelled = false
    setLoading(true)

    async function fetch_() {
      try {
        const token = await getToken()
        if (!token) { if (!cancelled) setLoading(false); return }
        const params = new URLSearchParams({ workspace_id: workspaceId! })
        if (email) params.set("email", email)
        const url = `${apiUrl()}/me/permissions?${params}`
        const data = await fetchPermissionsWithRetry(url, token, () => cancelled)
        if (!cancelled) {
          setRole(data.role as GuardRole)
          setPermissions(data.permissions.length > 0 ? permissionsFromList(data.permissions) : VIEWER_PERMISSIONS)
          setError(false)
        }
      } catch {
        // Fail closed: keep viewer permissions, but flag the error so pages
        // can say "couldn't load" instead of implying the user lacks access.
        if (!cancelled) { setRole(null); setPermissions(VIEWER_PERMISSIONS); setError(true) }
      } finally {
        if (!cancelled) setLoading(false)
      }
    }

    fetch_()
    return () => { cancelled = true }
  }, [workspaceId, isLoaded, isSignedIn, getToken, email, reloadKey])

  // While in the error state, refetch when the tab regains focus.
  useEffect(() => {
    if (!error) return
    const onFocus = () => refetch()
    window.addEventListener("focus", onFocus)
    return () => window.removeEventListener("focus", onFocus)
  }, [error, refetch])

  return (
    <GuardRoleContext.Provider value={{ role, permissions, loading, error, refetch }}>
      {children}
    </GuardRoleContext.Provider>
  )
}

export function GuardRoleAdminProvider({ children }: { children: ReactNode }) {
  return (
    <GuardRoleContext.Provider value={{ role: "admin", permissions: ADMIN_PERMISSIONS, loading: false, error: false, refetch: noop }}>
      {children}
    </GuardRoleContext.Provider>
  )
}

export function useGuardRoleContext(): GuardRoleState {
  return useContext(GuardRoleContext)
}
